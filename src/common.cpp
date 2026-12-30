#include "common.hpp"

#include <windows.h>

#include <algorithm>
#include <charconv>
#include <format>
#include <mutex>
#include <thread>
#include <utility>

namespace drop {

std::atomic_bool cancelled = false;

Error::Error(Exit code, std::string message, bool transient,
             std::optional<unsigned> retry_after)
    : std::runtime_error(std::move(message)), code(code), transient(transient),
      retry_after(retry_after) {}

void check_cancelled() {
    if (cancelled.load(std::memory_order_relaxed)) {
        throw Error(Exit::cancelled, "Cancelled.");
    }
}

void wait_or_cancel(std::chrono::milliseconds duration) {
    const auto until = std::chrono::steady_clock::now() + duration;
    while (std::chrono::steady_clock::now() < until) {
        check_cancelled();
        std::this_thread::sleep_until(std::min(until, std::chrono::steady_clock::now() +
                                                      std::chrono::milliseconds(50)));
    }
    check_cancelled();
}

std::string utf8(std::wstring_view text) {
    if (text.empty()) {
        return {};
    }
    const auto count = static_cast<int>(text.size());
    const auto length = WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS, text.data(),
                                            count, nullptr, 0, nullptr, nullptr);
    if (length <= 0) {
        throw Error(Exit::usage, "Invalid Unicode text.");
    }
    std::string result(static_cast<std::size_t>(length), '\0');
    WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS, text.data(), count,
                        result.data(), length, nullptr, nullptr);
    return result;
}

std::wstring wide(std::string_view text) {
    if (text.empty()) {
        return {};
    }
    const auto count = static_cast<int>(text.size());
    const auto length = MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, text.data(),
                                            count, nullptr, 0);
    if (length <= 0) {
        throw Error(Exit::usage, "Invalid UTF-8 text.");
    }
    std::wstring result(static_cast<std::size_t>(length), L'\0');
    MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, text.data(), count, result.data(), length);
    return result;
}

std::string lower(std::string_view text) {
    std::string result(text);
    for (auto& character : result) {
        if (character >= 'A' && character <= 'Z') {
            character = static_cast<char>(character + ('a' - 'A'));
        }
    }
    return result;
}

std::string_view trim(std::string_view text) {
    const auto begin = text.find_first_not_of(" \t\r\n\f");
    if (begin == std::string_view::npos) {
        return {};
    }
    return text.substr(begin, text.find_last_not_of(" \t\r\n\f") - begin + 1);
}

std::optional<std::uint64_t> number(std::string_view text) {
    text = trim(text);
    if (text.empty()) {
        return {};
    }
    std::uint64_t value = 0;
    const auto [end, error] = std::from_chars(text.data(), text.data() + text.size(), value);
    if (error != std::errc{} || end != text.data() + text.size()) {
        return {};
    }
    return value;
}

std::string display_text(std::string_view text, std::size_t limit) {
    std::wstring result;
    try {
        const auto decoded = wide(text);
        for (auto character : decoded) {
            if (character < L' ' || (character >= 0x7f && character <= 0x9f) ||
                (character >= 0x202a && character <= 0x202e) ||
                (character >= 0x2066 && character <= 0x2069)) {
                character = L' ';
            }
            result += character;
            if (result.size() >= limit && !(character >= 0xd800 && character <= 0xdbff)) {
                break;
            }
        }
    } catch (const Error&) {
        for (const auto character : text.substr(0, limit)) {
            result += character >= ' ' && character <= '~' ? character : L' ';
        }
    }
    return std::string(trim(utf8(result)));
}

std::string bytes_label(std::uint64_t size) {
    constexpr std::string_view units[]{"B", "KiB", "MiB", "GiB", "TiB"};
    double value = static_cast<double>(size);
    std::size_t unit = 0;
    while (value >= 1024.0 && unit + 1 < std::size(units)) {
        value /= 1024.0;
        ++unit;
    }
    return unit == 0 ? std::format("{} B", size) : std::format("{:.1f} {}", value, units[unit]);
}

std::string percent_encode(std::string_view text) {
    constexpr std::string_view digits = "0123456789ABCDEF";
    std::string result;
    for (const unsigned char character : text) {
        if ((character >= 'a' && character <= 'z') || (character >= 'A' && character <= 'Z') ||
            (character >= '0' && character <= '9') ||
            character == '-' || character == '_' || character == '.' || character == '~') {
            result += static_cast<char>(character);
        } else {
            result += '%';
            result += digits[character >> 4];
            result += digits[character & 15];
        }
    }
    return result;
}

std::string percent_decode(std::string_view text) {
    std::string result;
    for (std::size_t index = 0; index < text.size(); ++index) {
        if (text[index] == '%' && text.size() - index >= 3) {
            unsigned value = 0;
            const auto start = text.data() + index + 1;
            const auto [end, error] = std::from_chars(start, start + 2, value, 16);
            if (error == std::errc{} && end == start + 2) {
                result += static_cast<char>(value);
                index += 2;
                continue;
            }
        }
        result += text[index];
    }
    return result;
}

bool is_console(bool input) {
    DWORD mode = 0;
    return GetConsoleMode(GetStdHandle(input ? STD_INPUT_HANDLE : STD_OUTPUT_HANDLE), &mode) != 0;
}

void print(std::string_view text, bool error) {
    static std::mutex output_mutex;
    const std::lock_guard guard(output_mutex);
    const auto handle = GetStdHandle(error ? STD_ERROR_HANDLE : STD_OUTPUT_HANDLE);
    if (!handle || handle == INVALID_HANDLE_VALUE) {
        return;
    }
    DWORD count = 0;
    DWORD mode = 0;
    if (GetConsoleMode(handle, &mode)) {
        auto decoded = wide(text);
        WriteConsoleW(handle, decoded.data(), static_cast<DWORD>(decoded.size()), &count, nullptr);
    } else {
        WriteFile(handle, text.data(), static_cast<DWORD>(text.size()), &count, nullptr);
    }
}

}  // namespace drop
