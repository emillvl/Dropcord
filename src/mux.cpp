#include "mux.hpp"

#include "common.hpp"

#include <algorithm>
#include <array>

namespace drop {
namespace {

std::wstring quote(std::wstring_view argument) {
    std::wstring result = L"\"";
    std::size_t slashes = 0;
    for (const auto character : argument) {
        if (character == L'\\') {
            ++slashes;
        } else {
            result.append(character == L'"' ? slashes * 2 + 1 : slashes, L'\\');
            slashes = 0;
            result += character;
        }
    }
    result.append(slashes * 2, L'\\');
    return result + L'"';
}

class InheritedHandles {
public:
    explicit InheritedHandles(std::span<const HANDLE> handles) {
        SIZE_T bytes = 0;
        InitializeProcThreadAttributeList(nullptr, 1, 0, &bytes);
        if (bytes == 0) {
            throw Error(Exit::processing, "Could not size the FFmpeg process attributes.");
        }
        memory_.resize(bytes);
        const auto attributes = reinterpret_cast<LPPROC_THREAD_ATTRIBUTE_LIST>(memory_.data());
        if (!attributes || !InitializeProcThreadAttributeList(attributes, 1, 0, &bytes)) {
            throw Error(Exit::processing, "Could not configure the FFmpeg process.");
        }
        if (!UpdateProcThreadAttribute(attributes, 0, PROC_THREAD_ATTRIBUTE_HANDLE_LIST,
                const_cast<HANDLE*>(handles.data()), handles.size_bytes(), nullptr, nullptr)) {
            DeleteProcThreadAttributeList(attributes);
            throw Error(Exit::processing, "Could not restrict the FFmpeg process handles.");
        }
        list_ = attributes;
    }
    ~InheritedHandles() { DeleteProcThreadAttributeList(list_); }
    InheritedHandles(const InheritedHandles&) = delete;
    InheritedHandles& operator=(const InheritedHandles&) = delete;
    LPPROC_THREAD_ATTRIBUTE_LIST get() const { return list_; }

private:
    std::vector<std::byte> memory_;
    LPPROC_THREAD_ATTRIBUTE_LIST list_ = nullptr;
};

}  // namespace

fs::path ffmpeg_path() {
    std::wstring buffer(32768, L'\0');
    const auto count = GetEnvironmentVariableW(L"DROPCORD_FFMPEG", buffer.data(), static_cast<DWORD>(buffer.size()));
    if (count == 0 || count >= buffer.size()) {
        throw Error(Exit::processing, "Separate tracks need FFmpeg. Set DROPCORD_FFMPEG to the full path of ffmpeg.exe.");
    }
    buffer.resize(count);
    const fs::path executable(buffer);
    const auto name = lower(utf8(executable.filename().native()));
    if (!executable.is_absolute() || name != "ffmpeg.exe") {
        throw Error(Exit::processing, "DROPCORD_FFMPEG must point to an absolute ffmpeg.exe path.");
    }
    const auto attributes = GetFileAttributesW(system_path(executable).c_str());
    if (attributes == INVALID_FILE_ATTRIBUTES || (attributes & FILE_ATTRIBUTE_DIRECTORY)) {
        throw Error(Exit::processing, "The configured ffmpeg.exe file could not be opened.");
    }
    return executable;
}

void mux_tracks(const fs::path& ffmpeg, const StageFile& video, const StageFile& audio, StageFile& output) {
    SECURITY_ATTRIBUTES inherited{sizeof(SECURITY_ATTRIBUTES), nullptr, TRUE};
    HANDLE read_pipe = nullptr;
    HANDLE write_pipe = nullptr;
    if (!CreatePipe(&read_pipe, &write_pipe, &inherited, 65536)) {
        throw Error(Exit::processing, "Could not open the FFmpeg media pipe.");
    }
    const FileHandle reader(read_pipe);
    FileHandle writer(write_pipe);
    const FileHandle null_input(CreateFileW(L"NUL", GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE, &inherited,
                                            OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, nullptr));
    const FileHandle null_output(CreateFileW(L"NUL", GENERIC_WRITE, FILE_SHARE_READ | FILE_SHARE_WRITE, &inherited,
                                             OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, nullptr));
    if (!null_input || !null_output || !SetHandleInformation(reader.get(), HANDLE_FLAG_INHERIT, 0)) {
        throw Error(Exit::processing, "Could not prepare FFmpeg input and output.");
    }
    const std::array handles{writer.get(), null_input.get(), null_output.get()};
    const InheritedHandles inheritance(handles);
    STARTUPINFOEXW startup{};
    startup.StartupInfo.cb = sizeof(startup);
    startup.StartupInfo.dwFlags = STARTF_USESTDHANDLES;
    startup.StartupInfo.hStdInput = null_input.get();
    startup.StartupInfo.hStdOutput = writer.get();
    startup.StartupInfo.hStdError = null_output.get();
    startup.lpAttributeList = inheritance.get();

    const FileHandle job(CreateJobObjectW(nullptr, nullptr));
    JOBOBJECT_EXTENDED_LIMIT_INFORMATION limits{};
    limits.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
    if (!job || !SetInformationJobObject(job.get(), JobObjectExtendedLimitInformation, &limits, sizeof(limits))) {
        throw Error(Exit::processing, "Could not create a cancellable FFmpeg job.");
    }
    const auto executable = system_path(ffmpeg);
    auto command = quote(executable.native()) +
        L" -hide_banner -nostdin -v error -protocol_whitelist file -i " + quote(system_path(video.path()).native()) +
        L" -protocol_whitelist file -i " + quote(system_path(audio.path()).native()) +
        L" -map 0:v:0 -map 1:a:0 -map_metadata 0 -c copy -f mp4 "
        L"-movflags +frag_keyframe+empty_moov+default_base_moof pipe:1";
    PROCESS_INFORMATION created{};
    if (!CreateProcessW(executable.c_str(), command.data(), nullptr, nullptr, TRUE,
                        EXTENDED_STARTUPINFO_PRESENT | CREATE_SUSPENDED | CREATE_NO_WINDOW,
                        nullptr, nullptr, &startup.StartupInfo, &created)) {
        throw Error(Exit::processing, "Could not run the configured ffmpeg.exe.");
    }
    const FileHandle process(created.hProcess);
    const FileHandle thread(created.hThread);
    if (!AssignProcessToJobObject(job.get(), process.get()) || ResumeThread(thread.get()) == DWORD(-1)) {
        TerminateProcess(process.get(), 1);
        throw Error(Exit::processing, "Could not start FFmpeg inside the cancellable job.");
    }
    writer.close();
    std::vector<char> buffer(65536);
    auto latest_data = std::chrono::steady_clock::now();
    for (;;) {
        check_cancelled();
        DWORD available = 0;
        if (!PeekNamedPipe(reader.get(), nullptr, 0, nullptr, &available, nullptr)) {
            if (GetLastError() != ERROR_BROKEN_PIPE) {
                throw Error(Exit::processing, "Could not read FFmpeg output.");
            }
            break;
        }
        if (available == 0) {
            if (std::chrono::steady_clock::now() - latest_data > std::chrono::minutes(1)) {
                throw Error(Exit::processing, "FFmpeg stopped producing media.");
            }
            wait_or_cancel(std::chrono::milliseconds(15));
            continue;
        }
        DWORD count = 0;
        const auto chunk = std::min(available, static_cast<DWORD>(buffer.size()));
        if (!ReadFile(reader.get(), buffer.data(), chunk, &count, nullptr)) {
            throw Error(Exit::processing, "Could not read the remuxed media.");
        }
        output.append(std::string_view(buffer.data(), count));
        latest_data = std::chrono::steady_clock::now();
    }
    while (WaitForSingleObject(process.get(), 50) == WAIT_TIMEOUT) {
        check_cancelled();
        if (std::chrono::steady_clock::now() - latest_data > std::chrono::minutes(1)) {
            throw Error(Exit::processing, "FFmpeg did not finish remuxing the media.");
        }
    }
    DWORD status = 0;
    if (!GetExitCodeProcess(process.get(), &status) || status != 0 || output.size() == 0) {
        throw Error(Exit::processing, "FFmpeg could not combine the original audio and video tracks.");
    }
}

}  // namespace drop
