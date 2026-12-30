#include "cli.hpp"
#include "common.hpp"

#include <windows.h>

#include <format>

namespace {

BOOL WINAPI console_control(DWORD type) {
    if (type == CTRL_C_EVENT || type == CTRL_BREAK_EVENT) {
        drop::cancelled.store(true, std::memory_order_relaxed);
        return TRUE;
    }
    return FALSE;
}

}  // namespace

int wmain(int argc, wchar_t* argv[]) {
    SetConsoleCtrlHandler(console_control, TRUE);
    try {
        std::vector<std::wstring_view> arguments;
        for (int index = 1; index < argc; ++index) {
            arguments.emplace_back(argv[index]);
        }
        const auto options = drop::parse_cli(arguments);
        if (options.mode == drop::Mode::help) {
            drop::print(drop::help());
        } else if (options.mode == drop::Mode::version) {
            drop::print("Dropcord " DROPCORD_VERSION "\n");
        } else {
            throw drop::Error(drop::Exit::unsupported, "No retrieval engine is built yet.");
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
