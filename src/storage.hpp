#pragma once

#include "media.hpp"

#include <windows.h>

#include <filesystem>
#include <optional>
#include <span>
#include <vector>

namespace drop {

namespace fs = std::filesystem;

class FileHandle {
public:
    FileHandle() = default;
    explicit FileHandle(HANDLE value);
    ~FileHandle();
    FileHandle(FileHandle&& other) noexcept;
    FileHandle& operator=(FileHandle&& other) noexcept;
    explicit operator bool() const;
    HANDLE get() const;
    void close();

private:
    HANDLE value_ = INVALID_HANDLE_VALUE;
};

fs::path system_path(const fs::path& path);
fs::path output_folder(Kind kind);
fs::path prepare_output(const fs::path& path);
void check_space(const fs::path& directory, std::uint64_t size);
std::wstring safe_stem(std::string_view name);
std::size_t clean_parts(const fs::path& directory);

class StageFile {
public:
    explicit StageFile(fs::path directory);
    ~StageFile();
    StageFile(const StageFile&) = delete;
    StageFile& operator=(const StageFile&) = delete;

    void append(std::string_view bytes);
    void truncate(std::uint64_t size);
    std::string read(std::uint64_t offset, std::size_t length) const;
    fs::path finish(const fs::path& directory, std::wstring_view stem, std::string_view extension);
    const fs::path& directory() const { return directory_; }
    const fs::path& path() const { return path_; }
    std::uint64_t size() const { return size_; }

private:
    fs::path directory_;
    fs::path path_;
    FileHandle file_;
    std::uint64_t size_ = 0;
};

class ClipboardBatch {
public:
    ClipboardBatch();
    ~ClipboardBatch();
    ClipboardBatch(const ClipboardBatch&) = delete;
    ClipboardBatch& operator=(const ClipboardBatch&) = delete;
    const fs::path& directory() const { return directory_; }
    void keep() { keep_ = true; }

private:
    fs::path directory_;
    FileHandle lease_;
    bool keep_ = false;
};

std::size_t clean_batches(std::span<const fs::path> active_files);

}  // namespace drop
