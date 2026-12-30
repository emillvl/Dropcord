#include "cli.hpp"

#include "common.hpp"

namespace drop {

Options parse_cli(std::span<const std::wstring_view> arguments) {
    Options options;
    if (arguments.empty()) {
        options.mode = Mode::help;
        return options;
    }
    bool has_mode = false;
    const auto set_mode = [&](Mode mode) {
        if (has_mode) {
            throw Error(Exit::usage, "Choose one of --copy, --info, --clean, --help, or --version.");
        }
        options.mode = mode;
        has_mode = true;
    };
    for (std::size_t index = 0; index < arguments.size(); ++index) {
        const auto argument = arguments[index];
        if (argument == L"--copy") {
            set_mode(Mode::copy);
        } else if (argument == L"--info") {
            set_mode(Mode::info);
        } else if (argument == L"--clean") {
            set_mode(Mode::clean);
        } else if (argument == L"--help" || argument == L"-h") {
            set_mode(Mode::help);
        } else if (argument == L"--version") {
            set_mode(Mode::version);
        } else if (argument == L"--all" && !options.all) {
            options.all = true;
        } else if (argument == L"--out") {
            if (options.output || ++index == arguments.size() || arguments[index].empty() ||
                arguments[index].starts_with(L"--")) {
                throw Error(Exit::usage, "--out requires one directory.");
            }
            options.output.emplace(arguments[index]);
        } else if (argument.empty() || (argument.starts_with(L"-") && argument != L"-")) {
            throw Error(Exit::usage, "Unrecognized argument. Run drop --help.");
        } else {
            options.urls.push_back(utf8(argument));
        }
    }
    if (options.output && options.mode != Mode::save) {
        throw Error(Exit::usage, "--out can only be used when saving files.");
    }
    const auto standalone = options.mode == Mode::help || options.mode == Mode::version ||
        options.mode == Mode::clean;
    if (standalone && (options.all || !options.urls.empty())) {
        throw Error(Exit::usage, "--help, --version, and --clean are standalone commands.");
    }
    if (!standalone && options.urls.empty()) {
        throw Error(Exit::usage, "Supply a URL. Run drop --help for examples and options.");
    }
    if (options.urls.size() > 64) {
        throw Error(Exit::usage, "Supply at most 64 URLs per invocation.");
    }
    return options;
}

std::string_view help() {
    return
        "Dropcord retrieves authorized media from HTTP and HTTPS URLs.\n\n"
        "Usage\n"
        "  drop <url> [<url> ...] [--out <directory>] [--all]\n"
        "  drop <url> [<url> ...] --copy [--all]\n"
        "  drop <url> [<url> ...] --info\n"
        "  drop --clean | --version | --help\n\n"
        "Run drop by itself to see this help. Quote URLs in the command line.\n"
        "Use - in place of a URL to paste it at the prompt or read it from stdin.\n\n"
        "  --out    Save to a custom directory.\n"
        "  --copy   Put the downloaded files on the Windows clipboard.\n"
        "  --info   List authorized media and available metadata.\n"
        "  --all    Save one representation of each relevant item.\n"
        "  --clean  Remove expired temporary files.\n";
}

}  // namespace drop
