#pragma once

#include <filesystem>
#include <optional>
#include <span>
#include <string_view>
#include <vector>

namespace drop {

enum class Mode { save, copy, info, clean, help, version };

struct Options {
    Mode mode = Mode::save;
    bool all = false;
    std::optional<std::filesystem::path> output;
    std::vector<std::string> urls;
};

Options parse_cli(std::span<const std::wstring_view> arguments);
std::string_view help();

}  // namespace drop
