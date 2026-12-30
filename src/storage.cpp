#include "storage.hpp"

#include "common.hpp"

#include <shlobj.h>

#include <algorithm>
#include <array>
#include <format>
#include <utility>

namespace drop {
namespace {

constexpr std::wstring_view stage_prefix = L".dropcord-";
constexpr std::wstring_view stage_suffix = L".part";
constexpr std::wstring_view batch_prefix = L"clip-";
constexpr std::wstring_view lease_name = L".lease";
constexpr std::uint64_t ticks_per_day = 86400ULL * 10000000;

std::wstring unique_id() {
    GUID id{};
    if (FAILED(CoCreateGuid(&id))) {
        throw Error(Exit::internal, "Could not create a unique temporary filename.");
    }
    std::wstring result = std::format(L"{:08x}{:04x}{:04x}", id.Data1, id.Data2, id.Data3);
    for (const auto part : id.Data4) {
        result += std::format(L"{:02x}", part);
    }
    return result;
}

bool managed_name(std::wstring_view name, std::wstring_view prefix, std::wstring_view suffix = {}) {
    if (!name.starts_with(prefix) || !name.ends_with(suffix) ||
        name.size() != prefix.size() + 32 + suffix.size()) {
        return false;
    }
    return std::ranges::all_of(name.substr(prefix.size(), 32), [](wchar_t digit) {
        return (digit >= L'0' && digit <= L'9') || (digit >= L'a' && digit <= L'f');
    });
}

fs::path known_folder(REFKNOWNFOLDERID id) {
    wchar_t* folder = nullptr;
    const auto result = SHGetKnownFolderPath(id, KF_FLAG_DONT_VERIFY, nullptr, &folder);
    const std::unique_ptr<wchar_t, decltype(&CoTaskMemFree)> memory(folder, CoTaskMemFree);
    if (FAILED(result) || !folder || !*folder) {
        throw Error(Exit::destination, "Windows could not locate the requested Known Folder.");
    }
    return fs::path(folder);
}

fs::path cache_root(bool create) {
    auto root = known_folder(FOLDERID_LocalAppData) / L"Dropcord";
    for (const auto suffix : {L"", L"Clipboard"}) {
        if (*suffix) {
            root /= suffix;
        }
        if (create) {
            prepare_output(root);
        }
        const auto attributes = GetFileAttributesW(system_path(root).c_str());
        if (attributes == INVALID_FILE_ATTRIBUTES && !create &&
            (GetLastError() == ERROR_FILE_NOT_FOUND || GetLastError() == ERROR_PATH_NOT_FOUND)) {
            return {};
        }
        if (attributes == INVALID_FILE_ATTRIBUTES || !(attributes & FILE_ATTRIBUTE_DIRECTORY) ||
            (attributes & FILE_ATTRIBUTE_REPARSE_POINT)) {
            throw Error(Exit::destination, "The Dropcord clipboard cache directory is unavailable.");
        }
    }
    return root;
}

std::uint64_t ticks(FILETIME time) {
    return (static_cast<std::uint64_t>(time.dwHighDateTime) << 32) | time.dwLowDateTime;
}

bool older_than(FILETIME time, unsigned days) {
    FILETIME now{};
    GetSystemTimeAsFileTime(&now);
    const auto current = ticks(now);
    const auto modified = ticks(time);
    return current > modified && current - modified >= days * ticks_per_day;
}

bool normal_file(HANDLE handle, BY_HANDLE_FILE_INFORMATION& info) {
    return GetFileInformationByHandle(handle, &info) != 0 &&
        !(info.dwFileAttributes & (FILE_ATTRIBUTE_DIRECTORY | FILE_ATTRIBUTE_REPARSE_POINT));
}

std::vector<fs::directory_entry> entries(const fs::path& directory, std::size_t limit = 10000) {
    std::vector<fs::directory_entry> result;
    std::error_code error;
    fs::directory_iterator iterator(system_path(directory), error);
    const fs::directory_iterator end;
    while (!error && iterator != end && result.size() < limit) {
        result.push_back(*iterator);
        iterator.increment(error);
    }
    return result;
}

bool same_path(const fs::path& left, const fs::path& right) {
    const auto a = system_path(left).native();
    const auto b = system_path(right).native();
    return CompareStringOrdinal(a.c_str(), -1, b.c_str(), -1, TRUE) == CSTR_EQUAL;
}

std::size_t remove_batch(const fs::path& directory) {
    auto items = entries(directory);
    std::size_t removed = 0;
    for (const auto& item : items) {
        const auto attributes = GetFileAttributesW(item.path().c_str());
        if (attributes != INVALID_FILE_ATTRIBUTES && !(attributes & FILE_ATTRIBUTE_DIRECTORY) &&
            !(attributes & FILE_ATTRIBUTE_REPARSE_POINT) && DeleteFileW(item.path().c_str())) {
            ++removed;
        }
    }
    RemoveDirectoryW(system_path(directory).c_str());
    return removed;
}

void write_error(DWORD error) {
    if (error == ERROR_DISK_FULL || error == ERROR_HANDLE_DISK_FULL || error == ERROR_FILE_TOO_LARGE) {
        throw Error(Exit::storage, "There is not enough space for the media file.");
    }
    throw Error(Exit::destination, std::format("Windows could not write the media file (error {}).", error));
}

void seek(HANDLE handle, std::uint64_t offset) {
    LARGE_INTEGER position{};
    position.QuadPart = static_cast<LONGLONG>(offset);
    if (!SetFilePointerEx(handle, position, nullptr, FILE_BEGIN)) {
        throw Error(Exit::destination, "Could not seek within the temporary media file.");
    }
}

}  // namespace

FileHandle::FileHandle(HANDLE value) : value_(value) {}
FileHandle::~FileHandle() { close(); }

FileHandle::FileHandle(FileHandle&& other) noexcept
    : value_(std::exchange(other.value_, INVALID_HANDLE_VALUE)) {}

FileHandle& FileHandle::operator=(FileHandle&& other) noexcept {
    if (this != &other) {
        close();
        value_ = std::exchange(other.value_, INVALID_HANDLE_VALUE);
    }
    return *this;
}

FileHandle::operator bool() const { return value_ && value_ != INVALID_HANDLE_VALUE; }
HANDLE FileHandle::get() const { return value_; }

void FileHandle::close() {
    if (*this) {
        CloseHandle(value_);
    }
    value_ = INVALID_HANDLE_VALUE;
}

fs::path system_path(const fs::path& path) {
    std::error_code error;
    const auto full = fs::absolute(path, error).lexically_normal().make_preferred().native();
    if (error || full.empty()) {
        throw Error(Exit::destination, "Could not resolve the destination directory.");
    }
    if (full.starts_with(L"\\\\?\\UNC\\") ||
        (full.starts_with(L"\\\\?\\") && full.size() > 6 && full[5] == L':' && full[6] == L'\\')) {
        return fs::path(full);
    }
    if (full.starts_with(L"\\\\?\\") || full.starts_with(L"\\\\.\\") || full.starts_with(L"\\??\\")) {
        throw Error(Exit::destination, "The destination must be a Windows filesystem directory.");
    }
    if (full.starts_with(L"\\\\")) {
        return fs::path(L"\\\\?\\UNC\\" + full.substr(2));
    }
    return fs::path(L"\\\\?\\" + full);
}

fs::path output_folder(Kind kind) {
    switch (kind) {
    case Kind::video: return known_folder(FOLDERID_Videos) / L"Dropcord";
    case Kind::audio: return known_folder(FOLDERID_Music) / L"Dropcord";
    default: return known_folder(FOLDERID_Pictures) / L"Dropcord";
    }
}

fs::path prepare_output(const fs::path& path) {
    const auto extended = system_path(path);
    const auto root_size = extended.native().starts_with(L"\\\\?\\UNC\\") ? 8 : 6;
    if (extended.native().find(L':', root_size) != std::wstring::npos) {
        throw Error(Exit::destination, "The destination contains an invalid Windows path component.");
    }
    std::error_code error;
    fs::create_directories(extended, error);
    if (error || !fs::is_directory(extended, error) || error) {
        throw Error(Exit::destination, "Could not open or create the destination directory.");
    }
    return fs::absolute(path).lexically_normal().make_preferred();
}

void check_space(const fs::path& directory, std::uint64_t size) {
    ULARGE_INTEGER remaining{};
    if (!GetDiskFreeSpaceExW(system_path(directory).c_str(), &remaining, nullptr, nullptr)) {
        throw Error(Exit::destination, "Could not determine free space at the destination.");
    }
    if (remaining.QuadPart < size) {
        throw Error(Exit::storage, "There is not enough free space at the destination.");
    }
}

std::wstring safe_stem(std::string_view name) {
    auto result = wide(display_text(name, 160));
    const auto dot = result.find_last_of(L'.');
    if (dot != std::wstring::npos && dot > 0 && result.size() - dot <= 12 &&
        result.find_first_of(L"/\\", dot) == std::wstring::npos) {
        result.resize(dot);
    }
    for (auto& character : result) {
        if (std::wstring_view(L"<>:\"/\\|?*").contains(character)) {
            character = L'_';
        }
    }
    const auto begin = result.find_first_not_of(L" .");
    if (begin == std::wstring::npos) {
        return L"media";
    }
    result = result.substr(begin, result.find_last_not_of(L" .") - begin + 1);
    auto device = result.substr(0, result.find(L'.'));
    const auto final = device.find_last_not_of(L' ');
    if (final != std::wstring::npos) {
        device.resize(final + 1);
    }
    const auto folded = lower(utf8(device));
    const auto numbered = folded.starts_with("com") || folded.starts_with("lpt");
    const auto suffix = numbered ? std::string_view(folded).substr(3) : std::string_view{};
    if (folded == "con" || folded == "prn" || folded == "aux" || folded == "nul" ||
        folded == "conin$" || folded == "conout$" ||
        (numbered && ((suffix.size() == 1 && suffix.front() >= '0' && suffix.front() <= '9') ||
                     suffix == "¹" || suffix == "²" || suffix == "³"))) {
        result.insert(result.begin(), L'_');
    }
    return result;
}

std::size_t clean_parts(const fs::path& directory) {
    std::size_t removed = 0;
    for (const auto& item : entries(directory)) {
        if (!managed_name(item.path().filename().native(), stage_prefix, stage_suffix)) {
            continue;
        }
        FileHandle file(CreateFileW(item.path().c_str(), DELETE | FILE_READ_ATTRIBUTES, 0,
                                   nullptr, OPEN_EXISTING, FILE_FLAG_OPEN_REPARSE_POINT, nullptr));
        BY_HANDLE_FILE_INFORMATION info{};
        if (file && normal_file(file.get(), info) && older_than(info.ftLastWriteTime, 1)) {
            FILE_DISPOSITION_INFO deletion{TRUE};
            if (SetFileInformationByHandle(file.get(), FileDispositionInfo, &deletion, sizeof(deletion))) {
                ++removed;
            }
        }
    }
    return removed;
}

StageFile::StageFile(fs::path directory) : directory_(std::move(directory)) {
    path_ = directory_ / (std::wstring(stage_prefix) + unique_id() + std::wstring(stage_suffix));
    file_ = FileHandle(CreateFileW(system_path(path_).c_str(), GENERIC_READ | GENERIC_WRITE,
                                   FILE_SHARE_READ, nullptr, CREATE_NEW, FILE_ATTRIBUTE_NORMAL, nullptr));
    if (!file_) {
        write_error(GetLastError());
    }
}

StageFile::~StageFile() {
    file_.close();
    try {
        if (!path_.empty()) {
            DeleteFileW(system_path(path_).c_str());
        }
    } catch (const Error&) {
    }
}

void StageFile::append(std::string_view bytes) {
    if (bytes.empty()) {
        return;
    }
    if (bytes.size() > static_cast<std::uint64_t>(INT64_MAX) - size_) {
        throw Error(Exit::storage, "The media file is too large for Windows storage.");
    }
    const auto count = static_cast<DWORD>(bytes.size());
    DWORD written = 0;
    if (!WriteFile(file_.get(), bytes.data(), count, &written, nullptr)) {
        write_error(GetLastError());
    }
    if (written != count) {
        throw Error(Exit::storage, "Windows could not store the complete data block.");
    }
    size_ += written;
}

void StageFile::truncate(std::uint64_t size) {
    seek(file_.get(), size);
    if (!SetEndOfFile(file_.get())) {
        write_error(GetLastError());
    }
    size_ = size;
}

std::string StageFile::read(std::uint64_t offset, std::size_t length) const {
    if (offset > size_ || length > size_ - offset || length > UINT32_MAX) {
        throw Error(Exit::media, "The media file is truncated.");
    }
    std::string bytes(length, '\0');
    if (length != 0) {
        seek(file_.get(), offset);
        DWORD read_count = 0;
        if (!ReadFile(file_.get(), bytes.data(), static_cast<DWORD>(length), &read_count, nullptr) ||
            read_count != length) {
            throw Error(Exit::destination, "Could not read the temporary media file.");
        }
        seek(file_.get(), size_);
    }
    return bytes;
}

fs::path StageFile::finish(const fs::path& directory, std::wstring_view stem, std::string_view extension) {
    check_cancelled();
    if (!same_path(directory_, directory)) {
        check_space(directory, size_);
        StageFile target(directory);
        for (std::uint64_t offset = 0; offset < size_;) {
            check_cancelled();
            const auto chunk = read(offset, static_cast<std::size_t>(std::min<std::uint64_t>(size_ - offset, 262144)));
            target.append(chunk);
            offset += chunk.size();
        }
        return target.finish(directory, stem, extension);
    }
    if (!FlushFileBuffers(file_.get())) {
        write_error(GetLastError());
    }
    file_.close();
    const auto source = system_path(path_);
    const auto suffix = wide(extension);
    for (unsigned index = 0; index < 10000; ++index) {
        check_cancelled();
        const auto collision = index != 0 ? std::format(L" ({})", index + 1) : L"";
        const auto target = directory / (std::wstring(stem) + collision + suffix);
        const auto extended = system_path(target);
        if (MoveFileExW(source.c_str(), extended.c_str(), MOVEFILE_WRITE_THROUGH)) {
            path_.clear();
            return target;
        }
        const auto error = GetLastError();
        if (error != ERROR_FILE_EXISTS && error != ERROR_ALREADY_EXISTS &&
            !(error == ERROR_ACCESS_DENIED && GetFileAttributesW(extended.c_str()) != INVALID_FILE_ATTRIBUTES)) {
            write_error(error);
        }
    }
    throw Error(Exit::destination, "Could not choose an unused filename.");
}

ClipboardBatch::ClipboardBatch() {
    directory_ = cache_root(true) / (std::wstring(batch_prefix) + unique_id());
    if (!CreateDirectoryW(system_path(directory_).c_str(), nullptr)) {
        write_error(GetLastError());
    }
    try {
        lease_ = FileHandle(CreateFileW(system_path(directory_ / lease_name).c_str(), GENERIC_WRITE, 0,
                                        nullptr, CREATE_NEW, FILE_ATTRIBUTE_NORMAL, nullptr));
        if (!lease_) {
            write_error(GetLastError());
        }
    } catch (...) {
        RemoveDirectoryW(system_path(directory_).c_str());
        throw;
    }
}

ClipboardBatch::~ClipboardBatch() {
    FILETIME now{};
    GetSystemTimeAsFileTime(&now);
    SetFileTime(lease_.get(), nullptr, nullptr, &now);
    lease_.close();
    if (!keep_) {
        try {
            remove_batch(directory_);
        } catch (const std::exception&) {
        }
    }
}

std::size_t clean_batches(std::span<const fs::path> active_files) {
    const auto root = cache_root(false);
    if (root.empty()) {
        return 0;
    }
    std::size_t removed = 0;
    for (const auto& item : entries(root)) {
        if (!managed_name(item.path().filename().native(), batch_prefix)) {
            continue;
        }
        const auto attributes = GetFileAttributesW(item.path().c_str());
        if (attributes == INVALID_FILE_ATTRIBUTES || !(attributes & FILE_ATTRIBUTE_DIRECTORY) ||
            (attributes & FILE_ATTRIBUTE_REPARSE_POINT)) {
            continue;
        }
        if (std::ranges::any_of(active_files, [&](const auto& active) {
                return active.has_parent_path() && same_path(active.parent_path(), item.path());
            })) {
            continue;
        }
        const auto lock_path = system_path(item.path() / lease_name);
        FileHandle lease(CreateFileW(lock_path.c_str(), FILE_READ_ATTRIBUTES, 0, nullptr,
                                     OPEN_EXISTING, FILE_FLAG_OPEN_REPARSE_POINT, nullptr));
        BY_HANDLE_FILE_INFORMATION info{};
        if (lease && normal_file(lease.get(), info) && older_than(info.ftLastWriteTime, 7)) {
            lease.close();
            removed += remove_batch(item.path());
        } else if (!lease && GetFileAttributesW(lock_path.c_str()) == INVALID_FILE_ATTRIBUTES &&
                   GetLastError() == ERROR_FILE_NOT_FOUND) {
            WIN32_FILE_ATTRIBUTE_DATA directory_info{};
            if (GetFileAttributesExW(item.path().c_str(), GetFileExInfoStandard, &directory_info) &&
                older_than(directory_info.ftLastWriteTime, 7)) {
                removed += remove_batch(item.path());
            }
        }
    }
    return removed;
}

}  // namespace drop
