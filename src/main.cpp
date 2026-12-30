#include "app.hpp"
#include "common.hpp"

#include <windows.h>

#include <format>
#include <iostream>

namespace {

BOOL WINAPI console_control(DWORD type) {
    if (type == CTRL_C_EVENT || type == CTRL_BREAK_EVENT) {
        drop::cancelled.store(true, std::memory_order_relaxed);
        return TRUE;
    }
    return FALSE;
}

std::string read_url_from_stdin() {
    constexpr std::size_t limit = 16384;
    std::string input;
    if (drop::is_console(true)) {
        drop::print("Paste URL: ", true);
        std::wstring line(limit + 3, L'\0');
        DWORD count = 0;
        const auto read = ReadConsoleW(GetStdHandle(STD_INPUT_HANDLE), line.data(),
                                       static_cast<DWORD>(line.size()), &count, nullptr);
        drop::check_cancelled();
        if (!read) {
            throw drop::Error(drop::Exit::usage, "Could not read the URL from the terminal.");
        }
        input = drop::utf8(std::wstring_view(line.data(), count));
    } else {
        std::string line(limit + 3, '\0');
        std::cin.getline(line.data(), static_cast<std::streamsize>(line.size()));
        drop::check_cancelled();
        if (std::cin.fail()) {
            throw drop::Error(drop::Exit::usage, "Expected one URL line on standard input.");
        }
        const auto length = static_cast<std::size_t>(std::cin.gcount()) - (std::cin.eof() ? 0 : 1);
        input.assign(line.data(), length);
    }
    auto url = drop::trim(input);
    if (url.starts_with("\xef\xbb\xbf")) {
        url = drop::trim(url.substr(3));
    }
    if (url.size() >= 2 && ((url.starts_with('"') && url.ends_with('"')) ||
                            (url.starts_with('\'') && url.ends_with('\'')))) {
        url = drop::trim(url.substr(1, url.size() - 2));
    }
    if (url.empty() || url.size() > limit) {
        throw drop::Error(drop::Exit::usage, "Expected one HTTP or HTTPS URL on standard input.");
    }
    return std::string(url);
}

}  // namespace

int wmain(int argc, wchar_t* argv[]) {
    SetConsoleCtrlHandler(console_control, TRUE);
    try {
        std::vector<std::wstring_view> arguments;
        for (int index = 1; index < argc; ++index) {
            arguments.emplace_back(argv[index]);
        }
        auto options = drop::parse_cli(arguments);
        if (options.mode == drop::Mode::help) {
            drop::print(drop::help());
        } else if (options.mode == drop::Mode::version) {
            drop::print("Dropcord " DROPCORD_VERSION "\n");
        } else {
            for (auto& url : options.urls) {
                if (url == "-") {
                    url = read_url_from_stdin();
                }
            }
            return drop::run(options);
        }
        return 0;
    } catch (const drop::Error& error) {
        drop::print(std::format("Error: {}\n", error.what()), true);
        return static_cast<int>(error.code);
    } catch (const std::exception&) {
        drop::print("Error: Unexpected internal failure.\n", true);
        return static_cast<int>(drop::Exit::internal);
    }
}
