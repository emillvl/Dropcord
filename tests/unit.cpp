#include "cli.hpp"
#include "discovery.hpp"
#include "metadata.hpp"
#include "resolve.hpp"
#include "storage.hpp"

#include <array>
#include <format>
#include <iostream>
#include <thread>

namespace {

void require(bool result, std::string_view description) {
    if (!result) {
        throw std::runtime_error(std::string(description));
    }
}

template<class Function>
void rejects(Function function, drop::Exit code, std::string_view description) {
    try {
        function();
    } catch (const drop::Error& error) {
        require(error.code == code, description);
        return;
    }
    throw std::runtime_error(std::string(description));
}

void cli() {
    using namespace std::string_view_literals;
    using namespace drop;
    const std::array positional{L"https://example.com/雪.jpg?test=1"sv, L"--out"sv, L"C:\\media space"sv,
                                L"https://example.com/a.png"sv, L"--all"sv};
    const auto options = parse_cli(positional);
    require(options.urls.size() == 2 && options.output == fs::path(L"C:\\media space") && options.all,
            "CLI lost a positional URL, output path, or switch.");
    require(parse_cli({}).mode == Mode::help, "An invocation without arguments did not select help.");
    for (const auto flag : {L"--copy"sv, L"--info"sv, L"--all"sv}) {
        const std::array no_url{flag};
        rejects([&] { parse_cli(no_url); }, Exit::usage, "A media command succeeded without a URL.");
    }
    const std::array mixed{L"--copy"sv, L"--out"sv, L"folder"sv};
    rejects([&] { parse_cli(mixed); }, Exit::usage, "CLI accepted --out with --copy.");
    const std::array clean{L"--clean"sv, L"https://example.com"sv};
    rejects([&] { parse_cli(clean); }, Exit::usage, "CLI accepted a URL with --clean.");
}

void urls() {
    using namespace drop;
    const auto original = Url::parse("HTTPS://Example.com:443/a/b#fragment");
    require(original.host == "example.com" && !original.text.contains('#'), "URL was not normalized.");
    const auto resolved = original.resolve("../c%20d?auth=a%2Fb%2Bc");
    require(resolved.path == "/c%20d" && resolved.text.ends_with("?auth=a%2Fb%2Bc"),
            "Relative URL resolution changed the signed query.");
    require(Url::parse("https://example.com/雪.png").path == "/%e9%9b%aa.png" ||
            lower(Url::parse("https://example.com/雪.png").path) == "/%e9%9b%aa.png",
            "Unicode URL path was not encoded.");
    rejects([] { Url::parse("https://user:pass@example.com/file"); }, Exit::usage,
            "URL parser accepted credentials.");
    rejects([] { Url::parse("file:///C:/media.png"); }, Exit::usage,
            "URL parser accepted a local file scheme.");
    rejects([] { Url::parse("https://example.com/a\r\nb"); }, Exit::usage,
            "URL parser accepted a control character.");
    rejects([&] { Scope(original).allow(Url::parse("http://127.0.0.1:8899/")); }, Exit::authorization,
            "External URL was permitted to reach loopback.");
    require(host_is("player.youtube.com", "youtube.com") && !host_is("youtube.com.evil.test", "youtube.com"),
            "Domain matching did not respect label boundaries.");
    require(platform_name("mobile.twitter.com") == "X" && platform_name("x.com") == "X" &&
            platform_name("x.com.example.com").empty() && platform_name("pbs.twimg.com").empty(),
            "X webpages and direct media hosts were not distinguished.");
}

void metadata() {
    using namespace drop;
    const auto range = parse_content_range("bytes 9-24/25");
    require(range && range->first == 9 && range->last == 24 && range->total == 25,
            "Content-Range values were parsed incorrectly.");
    require(!parse_content_range("bytes 9-25/25"), "Invalid Content-Range was accepted.");
    require(suggested_filename("attachment; filename=\"a;test.png\"; filename*=UTF-8'en'caf%C3%A9.png")
            == "café.png", "Extended Content-Disposition filename did not take precedence.");
    Headers rate;
    rate.status = 429;
    rejects([&] { require_success(rate); }, Exit::rate_limit, "Rate-limit error was mapped incorrectly.");
    Headers forbidden;
    forbidden.status = 403;
    rejects([&] { require_success(forbidden); }, Exit::authorization, "HTTP access denial was mapped incorrectly.");
    require(iso_duration("PT1M2.5S") == 62.5 && !iso_duration("PT3S1H"), "ISO duration handling failed.");
    require(open_license("https://creativecommons.org/licenses/by-sa/4.0/") == "CC BY-SA 4.0" &&
            open_license("https://creativecommons.org.evil.test/licenses/by-sa/4.0/").empty(),
            "License URL was recognized incorrectly.");
}

void filenames() {
    using namespace drop;
    require(safe_stem("CON.jpg") == L"_CON", "A reserved DOS device name was accepted.");
    require(safe_stem("Lpt². ") == L"_Lpt²", "A Windows superscript device alias was accepted.");
    require(safe_stem("..\\escape.exe") == L"_escape", "A suggested filename retained traversal.");
    require(safe_stem("  İstanbul.gif  ") == L"İstanbul", "Unicode filename was lost.");
    require(safe_stem(" .. ") == L"media", "An empty sanitized name was accepted.");
}

void signatures() {
    using namespace std::string_view_literals;
    using namespace drop;
    require(sniff("GIF89a\x20\x00\x18\x00\x00\x00\x00"sv).format == Format::gif,
            "GIF signature was not recognized.");
    require(sniff("\x1a\x45\xdf\xa3\x01\x02\x42\x82\x84webm\x00\x00\x00"sv).format == Format::webm,
            "WebM signature was not recognized.");
    require(sniff("RIFF\x08\x00\x00\x00WAVEfmt "sv).format == Format::wav,
            "WAVE signature was not recognized.");
    require(sniff("{\"error\":\"x\"}", "video/mp4").format == Format::unknown,
            "MIME metadata overrode an invalid signature.");
    require(protocol_hint({}, "/manifest.m3u8") == Protocol::hls &&
            protocol_hint("application/dash+xml") == Protocol::dash, "Manifest format inference failed.");
}

void discovery() {
    using namespace drop;
    const auto page = Url::parse("https://example.com/articles/gallery");
    const auto html =
        "<!doctype html><title>Gallery</title>"
        "<link rel=license href=https://creativecommons.org/licenses/by/4.0/>"
        "<aside><img src=/avatar.jpg></aside><main>"
        "<picture><source srcset='photo-large.jpg 1280w'><img src=photo.jpg width=640 height=360></picture>"
        "<video controlslist=nodownload src=/blocked.mp4></video>";
    auto result = discover_html(page, Scope(page), html);
    require(result.title == "Gallery" && result.candidates.size() == 2 && result.has_restrictions,
            "Discovery missed a relevant or restricted element.");
    rank_candidates(result.candidates);
    require(result.candidates.front().width == 1280 && result.candidates.front().height == 720 &&
            result.candidates.front().authority == Authority::open_license &&
            result.candidates.front().item == result.candidates.back().item &&
            result.candidates.front().url.path == "/articles/photo-large.jpg",
            "Responsive resource ranking or collection grouping failed.");

    const auto post = Url::parse("https://www.instagram.com/reel/sample/");
    const auto platform = discover_html(post, Scope(post), html, false);
    require(platform.candidates.size() == 2 &&
            platform.candidates.front().authority == Authority::none &&
            platform.candidates.back().authority == Authority::none,
            "A platform's page-wide license was treated as permission for its media.");
    const auto offered = discover_html(post, Scope(post),
        "<main><a download href='/creator-offered.png'>Download original image</a></main>", false);
    require(offered.candidates.size() == 1 && offered.candidates.front().authority == Authority::download_link,
            "An explicit download link on a platform page was lost.");
}

double time_first_byte(std::wstring_view input) {
    using namespace drop;
    const auto url = Url::parse(utf8(input));
    Http http;
    auto first = std::chrono::steady_clock::time_point{};
    Request request;
    request.on_data = [&](std::string_view) {
        first = std::chrono::steady_clock::now();
        return false;
    };
    const auto start = std::chrono::steady_clock::now();
    const auto response = http.request(Scope(url), url, request);
    require_success(response.headers);
    require(first >= start, "The fixture did not send a body.");
    return std::chrono::duration<double, std::milli>(first - start).count();
}

BOOL WINAPI keep_test_console(DWORD event) {
    return event == CTRL_C_EVENT;
}

void test_cancellation(std::wstring_view executable, std::wstring_view url, const drop::fs::path& folder) {
    using namespace drop;
    using namespace std::chrono_literals;
    std::array<DWORD, 4> console{};
    require(GetConsoleProcessList(console.data(), static_cast<DWORD>(console.size())) == 1 &&
                console.front() == GetCurrentProcessId(),
            "Cancellation test requires a new, isolated console.");
    require(SetConsoleCtrlHandler(keep_test_console, TRUE) != 0, "Could not protect the test console.");
    require(!executable.contains(L'"') && !url.contains(L'"') && !folder.native().contains(L'"'),
            "Unexpected quote in cancellation test arguments.");
    require(!fs::exists(folder) || fs::is_empty(folder), "Cancellation test destination is not empty.");
    auto command = std::format(L"\"{}\" \"{}\" --out \"{}\"", executable, url, folder.native());
    STARTUPINFOW startup{};
    startup.cb = sizeof(startup);
    startup.dwFlags = STARTF_USESTDHANDLES;
    startup.hStdInput = GetStdHandle(STD_INPUT_HANDLE);
    startup.hStdOutput = GetStdHandle(STD_OUTPUT_HANDLE);
    startup.hStdError = GetStdHandle(STD_ERROR_HANDLE);
    PROCESS_INFORMATION created{};
    require(CreateProcessW(std::wstring(executable).c_str(), command.data(), nullptr, nullptr, TRUE,
                           0, nullptr, nullptr, &startup, &created) != 0,
            "Could not start Dropcord in the test console.");
    const FileHandle process(created.hProcess);
    const FileHandle thread(created.hThread);
    try {
        bool writing = false;
        const auto deadline = std::chrono::steady_clock::now() + 2s;
        while (!writing && std::chrono::steady_clock::now() < deadline) {
            if (fs::is_directory(folder)) {
                for (const auto& file : fs::directory_iterator(folder)) {
                    if (file.path().extension() == L".part") {
                        const FileHandle partial(CreateFileW(file.path().c_str(), FILE_READ_ATTRIBUTES,
                            FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE, nullptr,
                            OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, nullptr));
                        LARGE_INTEGER length{};
                        if (partial && GetFileSizeEx(partial.get(), &length) && length.QuadPart > 0) {
                            writing = true;
                            break;
                        }
                    }
                }
            }
            if (WaitForSingleObject(process.get(), 0) == WAIT_OBJECT_0) {
                DWORD exit = 0;
                GetExitCodeProcess(process.get(), &exit);
                throw std::runtime_error(std::format("Dropcord exited before cancellation (exit {}).", exit));
            }
            if (!writing) std::this_thread::sleep_for(15ms);
        }
        require(writing, "The slow transfer did not write a partial file.");
        const auto start = std::chrono::steady_clock::now();
        require(GenerateConsoleCtrlEvent(CTRL_C_EVENT, 0) != 0, "Could not issue Ctrl+C in the isolated console.");
        require(WaitForSingleObject(process.get(), 3000) == WAIT_OBJECT_0, "Dropcord did not respond to Ctrl+C.");
        const auto latency = std::chrono::duration<double, std::milli>(
            std::chrono::steady_clock::now() - start).count();
        DWORD exit = 0;
        require(GetExitCodeProcess(process.get(), &exit) && exit == 130, "Ctrl+C did not yield exit 130.");
        require(fs::is_empty(folder), "Cancellation left a partial or completed media file.");
        std::cout << std::format("Ctrl+C to exit: {:.1f} ms; no file remained.\n", latency);
    } catch (...) {
        TerminateProcess(process.get(), 1);
        throw;
    }
}

}  // namespace

int wmain(int argc, wchar_t* argv[]) {
    try {
        if (argc == 5 && std::wstring_view(argv[1]) == L"--cancel") {
            test_cancellation(argv[2], argv[3], argv[4]);
            return 0;
        }
        const drop::Curl runtime;
        if (argc == 3 && std::wstring_view(argv[1]) == L"--first-byte") {
            std::cout << std::format("{:.3f}\n", time_first_byte(argv[2]));
            return 0;
        }
        cli();
        urls();
        metadata();
        filenames();
        signatures();
        discovery();
        std::cout << "Dropcord unit tests passed.\n";
        return 0;
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
