#pragma once

#include <atomic>
#include <chrono>
#include <cstdint>
#include <optional>
#include <stdexcept>
#include <string>
#include <string_view>

namespace drop {

enum class Exit {
    success = 0,
    usage = 2,
    unsupported = 3,
    authorization = 4,
    rate_limit = 5,
    network = 6,
    storage = 7,
    media = 8,
    destination = 9,
    clipboard = 10,
    processing = 11,
    internal = 12,
    cancelled = 130
};

class Error : public std::runtime_error {
public:
    Error(Exit code, std::string message, bool transient = false,
          std::optional<unsigned> retry_after = {});

    Exit code;
    bool transient;
    std::optional<unsigned> retry_after;
};

extern std::atomic_bool cancelled;
void check_cancelled();
void wait_or_cancel(std::chrono::milliseconds duration);

std::string utf8(std::wstring_view text);
std::wstring wide(std::string_view text);
std::string lower(std::string_view text);
std::string_view trim(std::string_view text);
std::optional<std::uint64_t> number(std::string_view text);
std::string display_text(std::string_view text, std::size_t limit = 200);
std::string bytes_label(std::uint64_t size);
std::string percent_encode(std::string_view text);
std::string percent_decode(std::string_view text);

void print(std::string_view text, bool error = false);
bool is_console(bool input = false);

}  // namespace drop
