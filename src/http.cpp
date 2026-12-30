#include "http.hpp"

#include <winsock2.h>
#include <ws2tcpip.h>
#include <windows.h>

#include <algorithm>
#include <array>
#include <cstdlib>
#include <format>
#include <limits>
#include <set>

namespace drop {
namespace {

using CurlUrl = std::unique_ptr<CURLU, decltype(&curl_url_cleanup)>;

std::string url_part(CURLU* handle, CURLUPart part, unsigned flags = 0) {
    char* value = nullptr;
    if (curl_url_get(handle, part, &value, flags) != CURLUE_OK) {
        return {};
    }
    const std::unique_ptr<char, decltype(&curl_free)> allocated(value, curl_free);
    return std::string(value);
}

std::string encode_url_bytes(std::string_view input) {
    if (input.empty() || input.size() > 16384 || std::ranges::any_of(input, [](unsigned char c) {
            return c < 0x20 || c == 0x7f || c == '\\';
        })) {
        throw Error(Exit::usage, "Invalid HTTP or HTTPS URL.");
    }
    std::string result;
    const auto protocol = input.find("://");
    const auto authority = input.starts_with("//") ? 2 : protocol != std::string_view::npos
        ? protocol + 3 : std::string_view::npos;
    const auto authority_end = authority != std::string_view::npos
        ? input.find_first_of("/?#", authority) : 0;
    for (std::size_t index = 0; index < input.size(); ++index) {
        const auto character = static_cast<unsigned char>(input[index]);
        if (character == ' ' || (character >= 0x80 && index >= authority_end)) {
            result += percent_encode(input.substr(index, 1));
        } else {
            result += static_cast<char>(character);
        }
    }
    return result;
}

Url parse_url(std::string_view input, const Url* base) {
    const CurlUrl handle(curl_url(), curl_url_cleanup);
    if (!handle) {
        throw Error(Exit::internal, "Could not allocate a URL parser.");
    }
    const auto encoded = encode_url_bytes(trim(input));
    const auto base_error = base ? curl_url_set(handle.get(), CURLUPART_URL, base->text.c_str(), 0)
                                 : CURLUE_OK;
    if (base_error != CURLUE_OK ||
        curl_url_set(handle.get(), CURLUPART_URL, encoded.c_str(), CURLU_DISALLOW_USER) != CURLUE_OK) {
        throw Error(Exit::usage, "Enter an HTTP or HTTPS URL without embedded credentials.");
    }
    curl_url_set(handle.get(), CURLUPART_FRAGMENT, nullptr, 0);
    Url url;
    url.scheme = lower(url_part(handle.get(), CURLUPART_SCHEME));
    url.host = lower(url_part(handle.get(), CURLUPART_HOST, CURLU_PUNYCODE));
    if (url.host.ends_with(".")) {
        url.host.pop_back();
    }
    url.port = url_part(handle.get(), CURLUPART_PORT, CURLU_DEFAULT_PORT);
    url.path = url_part(handle.get(), CURLUPART_PATH);
    url.text = url_part(handle.get(), CURLUPART_URL, CURLU_PUNYCODE | CURLU_NO_DEFAULT_PORT);
    if ((url.scheme != "https" && url.scheme != "http") || url.host.empty() ||
        url.port.empty() || url.port == "0" || url.text.empty() ||
        !url_part(handle.get(), CURLUPART_ZONEID).empty()) {
        throw Error(Exit::usage, "Invalid HTTP or HTTPS URL.");
    }
    return url;
}

bool local_v4(unsigned long address) {
    return (address >> 24) == 127;
}

bool public_v4(unsigned long address) {
    const auto a = (address >> 24) & 255;
    const auto b = (address >> 16) & 255;
    const auto c = (address >> 8) & 255;
    return a != 0 && a != 10 && a != 127 && a < 224 &&
        !(a == 100 && b >= 64 && b <= 127) && !(a == 169 && b == 254) &&
        !(a == 172 && b >= 16 && b <= 31) &&
        !(a == 192 && (b == 168 || (b == 0 && (c == 0 || c == 2)) || (b == 88 && c == 99))) &&
        !(a == 198 && (b == 18 || b == 19 || (b == 51 && c == 100))) &&
        !(a == 203 && b == 0 && c == 113);
}

bool address_allowed(const curl_sockaddr& address, bool local) {
    if (address.family == AF_INET && address.addrlen >= sizeof(sockaddr_in)) {
        const auto& ipv4 = reinterpret_cast<const sockaddr_in&>(address.addr);
        const auto value = ntohl(ipv4.sin_addr.s_addr);
        return local ? local_v4(value) : public_v4(value);
    }
    if (address.family == AF_INET6 && address.addrlen >= sizeof(sockaddr_in6)) {
        const auto& ipv6 = reinterpret_cast<const sockaddr_in6&>(address.addr);
        const auto* bytes = ipv6.sin6_addr.s6_addr;
        if (IN6_IS_ADDR_LOOPBACK(&ipv6.sin6_addr)) {
            return local;
        }
        if (IN6_IS_ADDR_V4MAPPED(&ipv6.sin6_addr)) {
            const auto value = (static_cast<unsigned long>(bytes[12]) << 24) |
                (static_cast<unsigned long>(bytes[13]) << 16) |
                (static_cast<unsigned long>(bytes[14]) << 8) | bytes[15];
            return local ? local_v4(value) : public_v4(value);
        }
        return !local && (bytes[0] & 0xe0) == 0x20 &&
            !(bytes[0] == 0x20 && bytes[1] == 0x02) &&
            !(bytes[0] == 0x20 && bytes[1] == 0x01 &&
              (bytes[2] < 2 || (bytes[2] == 0x0d && bytes[3] == 0xb8))) &&
            !(bytes[0] == 0x3f && bytes[1] == 0xff);
    }
    return false;
}

struct Transfer {
    const Request& request;
    const Url& url;
    bool local;
    Headers headers;
    std::exception_ptr error;
    std::size_t header_bytes = 0;
    bool opened = false;
    bool blocked = false;
    bool accepted_headers = false;
    bool stopped = false;
};

curl_socket_t open_socket(void* data, curlsocktype purpose, curl_sockaddr* address) {
    auto& transfer = *static_cast<Transfer*>(data);
    if (purpose != CURLSOCKTYPE_IPCXN || !address_allowed(*address, transfer.local)) {
        transfer.blocked = true;
        return CURL_SOCKET_BAD;
    }
    transfer.opened = true;
    return socket(address->family, address->socktype, address->protocol);
}

std::optional<unsigned> retry_after(std::string_view value) {
    if (const auto seconds = number(value)) {
        return static_cast<unsigned>(std::min<std::uint64_t>(*seconds, 86400));
    }
    const auto when = curl_getdate(std::string(value).c_str(), nullptr);
    if (when != -1) {
        const auto seconds = std::difftime(when, std::time(nullptr));
        return static_cast<unsigned>(std::clamp(seconds, 0.0, 86400.0));
    }
    return {};
}

std::size_t header_callback(char* data, std::size_t size, std::size_t count, void* context) {
    auto& transfer = *static_cast<Transfer*>(context);
    try {
        const auto bytes = size * count;
        transfer.header_bytes += bytes;
        if (transfer.header_bytes > 65536) {
            throw Error(Exit::network, "Response headers exceeded the size limit.");
        }
        if (transfer.accepted_headers) {
            return bytes;
        }
        const auto line = trim(std::string_view(data, bytes));
        auto& headers = transfer.headers;
        if (line.starts_with("HTTP/")) {
            headers = {};
            const auto start = line.find(' ');
            if (start != std::string_view::npos) {
                headers.status = static_cast<unsigned>(number(line.substr(start + 1, 3)).value_or(0));
            }
            return bytes;
        }
        const auto colon = line.find(':');
        if (colon == std::string_view::npos) {
            return bytes;
        }
        const auto name = lower(line.substr(0, colon));
        const auto value = trim(line.substr(colon + 1));
        if (std::ranges::any_of(value, [](unsigned char c) noexcept { return c < 0x20 || c == 0x7f; })) {
            return bytes;
        }
        if (name == "content-length") {
            const auto length = number(value);
            if (!length || (headers.has_length && length != headers.length)) {
                throw Error(Exit::network, "Invalid response length.");
            }
            headers.has_length = true;
            headers.length = length;
        } else if (name == "content-type") {
            headers.type = lower(trim(value.substr(0, value.find(';'))));
        } else if (name == "content-disposition") {
            headers.disposition = value;
        } else if (name == "content-encoding") {
            headers.encoding = lower(value);
        } else if (name == "content-range") {
            headers.content_range = parse_content_range(value);
        } else if (name == "location") {
            headers.location = value;
        } else if (name == "etag") {
            headers.etag = value;
        } else if (name == "retry-after") {
            headers.retry_after = retry_after(value);
        }
        return bytes;
    } catch (...) {
        transfer.error = std::current_exception();
        return 0;
    }
}

bool accept_headers(Transfer& transfer) {
    if (!transfer.accepted_headers) {
        transfer.accepted_headers = true;
        if (!transfer.headers.success() ||
            (transfer.request.on_headers && !transfer.request.on_headers(transfer.headers, transfer.url))) {
            transfer.stopped = true;
        }
    }
    return !transfer.stopped;
}

std::size_t data_callback(char* data, std::size_t size, std::size_t count, void* context) {
    auto& transfer = *static_cast<Transfer*>(context);
    try {
        check_cancelled();
        if (!accept_headers(transfer)) {
            return 0;
        }
        const auto bytes = size * count;
        if (!transfer.request.on_data || !transfer.request.on_data(std::string_view(data, bytes))) {
            transfer.stopped = true;
            return 0;
        }
        return bytes;
    } catch (...) {
        transfer.error = std::current_exception();
        return 0;
    }
}

long limit_from_environment(const wchar_t* name, long fallback, long minimum, long maximum) {
    wchar_t value[24]{};
    const auto length = GetEnvironmentVariableW(name, value, static_cast<DWORD>(std::size(value)));
    if (length == 0 || length >= std::size(value)) {
        return fallback;
    }
    const auto parsed = number(utf8(std::wstring_view(value, length)));
    return parsed && *parsed >= static_cast<unsigned long>(minimum) &&
           *parsed <= static_cast<unsigned long>(maximum) ? static_cast<long>(*parsed) : fallback;
}

template<class T>
void option(CURL* handle, CURLoption key, T value) {
    if (curl_easy_setopt(handle, key, value) != CURLE_OK) {
        throw Error(Exit::internal, "Could not configure the HTTP client.");
    }
}

void check_multi(CURLMcode result) {
    if (result != CURLM_OK) {
        throw Error(Exit::internal, "Could not run the HTTP client.");
    }
}

void check_curl(CURLcode result, const Transfer& transfer) {
    if (transfer.error) {
        std::rethrow_exception(transfer.error);
    }
    if (result == CURLE_OK || (result == CURLE_WRITE_ERROR && transfer.stopped)) {
        return;
    }
    if (transfer.blocked && !transfer.opened) {
        throw Error(Exit::authorization, "The URL resolved to a blocked network address.");
    }
    switch (result) {
    case CURLE_PEER_FAILED_VERIFICATION:
    case CURLE_SSL_CONNECT_ERROR:
    case CURLE_SSL_CERTPROBLEM:
    case CURLE_SSL_CACERT_BADFILE:
        throw Error(Exit::network, "The secure connection could not be verified.");
    case CURLE_OPERATION_TIMEDOUT:
        throw Error(Exit::network, "The request timed out.", true);
    case CURLE_COULDNT_RESOLVE_HOST:
        throw Error(Exit::network, "The server name could not be resolved.", true);
    case CURLE_COULDNT_CONNECT:
    case CURLE_SEND_ERROR:
    case CURLE_RECV_ERROR:
    case CURLE_PARTIAL_FILE:
    case CURLE_GOT_NOTHING:
        throw Error(Exit::network, "The server connection ended before the transfer completed.", true);
    default:
        throw Error(Exit::network, std::format("HTTP transfer failed (curl {}).", static_cast<int>(result)));
    }
}

bool redirect(unsigned status) {
    return status == 301 || status == 302 || status == 303 || status == 307 || status == 308;
}

}  // namespace

Curl::Curl() {
    if (curl_global_init(CURL_GLOBAL_DEFAULT) != CURLE_OK) {
        throw Error(Exit::internal, "Could not start the HTTP client.");
    }
}

Curl::~Curl() {
    curl_global_cleanup();
}

Url Url::parse(std::string_view text) {
    return parse_url(text, nullptr);
}

Url Url::resolve(std::string_view reference) const {
    return parse_url(reference, this);
}

std::string Url::origin() const {
    return scheme + "://" + host + ':' + port;
}

bool Url::local() const {
    IN_ADDR v4{};
    return host == "localhost" || host == "[::1]" ||
        (InetPtonA(AF_INET, host.c_str(), &v4) == 1 && local_v4(ntohl(v4.s_addr)));
}

bool host_is(std::string_view host, std::string_view domain) {
    return host == domain || (host.size() > domain.size() && host.ends_with(domain) &&
                             host[host.size() - domain.size() - 1] == '.');
}

bool playback_host(std::string_view host) {
    return host_is(host, "googlevideo.com") || host_is(host, "ttvnw.net") ||
           host_is(host, "v.redd.it") || host_is(host, "youtube-nocookie.com");
}

std::string_view platform_name(std::string_view host) {
    constexpr std::pair<std::string_view, std::string_view> platforms[]{
        {"youtube.com", "YouTube"}, {"youtu.be", "YouTube"},
        {"x.com", "X"}, {"twitter.com", "X"},
        {"instagram.com", "Instagram"},
        {"facebook.com", "Facebook"}, {"fb.watch", "Facebook"},
        {"tiktok.com", "TikTok"},
        {"pinterest.com", "Pinterest"}, {"pin.it", "Pinterest"},
        {"reddit.com", "Reddit"}, {"redd.it", "Reddit"},
        {"vimeo.com", "Vimeo"}, {"twitch.tv", "Twitch"},
        {"dailymotion.com", "Dailymotion"}, {"dai.ly", "Dailymotion"},
        {"flickr.com", "Flickr"}
    };
    const auto platform = std::ranges::find_if(platforms, [&](const auto& entry) {
        return host_is(host, entry.first);
    });
    return platform == std::end(platforms) ? std::string_view{} : platform->second;
}

bool platform_page_host(std::string_view host) {
    return !platform_name(host).empty();
}

Scope::Scope(const Url& user_url) : local_origin(user_url.local() ? user_url.origin() : "") {}

void Scope::allow(const Url& url) const {
    if (playback_host(url.host)) {
        throw Error(Exit::authorization, "The URL is a playback resource without a supported download interface.");
    }
    if (url.origin() != local_origin &&
        (url.local() || (!url.host.contains('.') && !url.host.starts_with('[')) ||
         host_is(url.host, "localhost") || host_is(url.host, "local") ||
         host_is(url.host, "internal") || host_is(url.host, "home.arpa"))) {
        throw Error(Exit::authorization, "The URL points to a blocked local network resource.");
    }
}

bool Headers::attachment() const {
    return lower(trim(std::string_view(disposition).substr(0, disposition.find(';')))) == "attachment";
}

Http::Http() : easy_(curl_easy_init(), curl_easy_cleanup), multi_(curl_multi_init(), curl_multi_cleanup) {
    if (!easy_ || !multi_) {
        throw Error(Exit::internal, "Could not create a network worker.");
    }
    check_multi(curl_multi_setopt(multi_.get(), CURLMOPT_MAXCONNECTS, 6L));
}

Response Http::request(const Scope& scope, const Url& initial, const Request& request) {
    Url url = initial;
    std::set<std::string> redirects;
    for (unsigned hop = 0; hop <= 8; ++hop) {
        check_cancelled();
        scope.allow(url);
        if (!redirects.insert(url.text).second) {
            throw Error(Exit::network, "The server returned a redirect loop.");
        }
        Transfer transfer{request, url, url.origin() == scope.local_origin, {}, {}};
        auto* easy = easy_.get();
        curl_easy_reset(easy);
        option(easy, CURLOPT_URL, url.text.c_str());
        option(easy, CURLOPT_PROTOCOLS_STR, "http,https");
        option(easy, CURLOPT_PROXY, "");
        option(easy, CURLOPT_HTTP_VERSION, static_cast<long>(CURL_HTTP_VERSION_1_1));
        option(easy, CURLOPT_SSL_VERIFYPEER, 1L);
        option(easy, CURLOPT_SSL_VERIFYHOST, 2L);
        option(easy, CURLOPT_SSLVERSION, static_cast<long>(CURL_SSLVERSION_TLSv1_2));
        option(easy, CURLOPT_NETRC, static_cast<long>(CURL_NETRC_IGNORED));
        option(easy, CURLOPT_CONNECTTIMEOUT_MS,
               limit_from_environment(L"DROPCORD_CONNECT_TIMEOUT_MS", 8000, 200, 120000));
        option(easy, CURLOPT_LOW_SPEED_TIME,
               limit_from_environment(L"DROPCORD_IDLE_TIMEOUT_SECONDS", 15, 1, 600));
        option(easy, CURLOPT_LOW_SPEED_LIMIT, 1L);
        option(easy, CURLOPT_NOBODY, request.head ? 1L : 0L);
        option(easy, CURLOPT_USERAGENT, "Dropcord/" DROPCORD_VERSION " (Windows media CLI)");
        option(easy, CURLOPT_HTTP_CONTENT_DECODING, 0L);
        option(easy, CURLOPT_OPENSOCKETFUNCTION, open_socket);
        option(easy, CURLOPT_OPENSOCKETDATA, &transfer);
        option(easy, CURLOPT_HEADERFUNCTION, header_callback);
        option(easy, CURLOPT_HEADERDATA, &transfer);
        option(easy, CURLOPT_WRITEFUNCTION, data_callback);
        option(easy, CURLOPT_WRITEDATA, &transfer);
        if (request.metadata) {
            option(easy, CURLOPT_TIMEOUT_MS,
                   limit_from_environment(L"DROPCORD_METADATA_TIMEOUT_MS", 15000, 200, 180000));
        }
        if (!request.range.empty()) {
            option(easy, CURLOPT_RANGE, request.range.c_str());
        }

        struct HeaderList {
            curl_slist* list = nullptr;
            ~HeaderList() { curl_slist_free_all(list); }
            void add(const std::string& header) {
                auto* next = curl_slist_append(list, header.c_str());
                if (!next) {
                    throw Error(Exit::internal, "Could not allocate request headers.");
                }
                list = next;
            }
        } headers;
        headers.add("Accept-Encoding: identity");
        if (!request.accept.empty()) {
            headers.add("Accept: " + request.accept);
        }
        if (!request.if_range.empty()) {
            if (url.origin() != initial.origin()) {
                throw Error(Exit::network, "The resumed file redirected to a different server.");
            }
            headers.add("If-Range: " + request.if_range);
        }
        option(easy, CURLOPT_HTTPHEADER, headers.list);

        check_multi(curl_multi_add_handle(multi_.get(), easy));
        struct Attached {
            CURLM* multi;
            CURL* easy;
            ~Attached() { curl_multi_remove_handle(multi, easy); }
        } attached{multi_.get(), easy};

        int active = 0;
        do {
            check_cancelled();
            check_multi(curl_multi_perform(multi_.get(), &active));
            if (active) {
                check_multi(curl_multi_poll(multi_.get(), nullptr, 0, 100, nullptr));
            }
        } while (active);
        int queued = 0;
        const auto* finish = curl_multi_info_read(multi_.get(), &queued);
        if (!finish || finish->msg != CURLMSG_DONE) {
            throw Error(Exit::internal, "Missing HTTP transfer result.");
        }
        check_cancelled();
        check_curl(finish->data.result, transfer);
        if (!redirect(transfer.headers.status)) {
            if (transfer.headers.status == 0) {
                throw Error(Exit::network, "The server returned no HTTP status.");
            }
            accept_headers(transfer);
            return {url, std::move(transfer.headers), transfer.stopped};
        }
        try {
            auto target = url.resolve(transfer.headers.location);
            if (url.scheme == "https" && target.scheme == "http") {
                throw Error(Exit::authorization, "The server attempted to redirect HTTPS to HTTP.");
            }
            url = std::move(target);
        } catch (const Error& error) {
            if (error.code != Exit::usage) {
                throw;
            }
            throw Error(Exit::network, "The server returned an invalid redirect.");
        }
    }
    throw Error(Exit::network, "The server returned too many redirects.");
}

void require_success(const Headers& headers) {
    if (headers.success()) {
        return;
    }
    const auto code = headers.status;
    if (code == 401 || code == 403 || code == 407 || code == 451) {
        throw Error(Exit::authorization, std::format("The server denied access (HTTP {}).", code));
    }
    if (code == 429) {
        const auto time = headers.retry_after
            ? std::format(" Try again in {} seconds.", *headers.retry_after) : " Try again later.";
        throw Error(Exit::rate_limit, "The server is rate limiting requests (HTTP 429)." + time);
    }
    if (code == 404 || code == 410) {
        throw Error(Exit::unsupported, "The resource was removed, expired, or could not be found.");
    }
    if (code == 408 || code == 500 || code == 502 || code == 503 || code == 504) {
        throw Error(Exit::network, std::format("The server is temporarily unavailable (HTTP {}).", code),
                    true, headers.retry_after);
    }
    throw Error(Exit::network, std::format("The request failed (HTTP {}).", code));
}

std::optional<ByteRange> parse_content_range(std::string_view value) {
    if (!value.starts_with("bytes ")) {
        return {};
    }
    value.remove_prefix(6);
    const auto hyphen = value.find('-');
    const auto slash = value.find('/');
    if (hyphen == std::string_view::npos || slash == std::string_view::npos || hyphen >= slash) {
        return {};
    }
    const auto first = number(value.substr(0, hyphen));
    const auto last = number(value.substr(hyphen + 1, slash - hyphen - 1));
    const auto total = number(value.substr(slash + 1));
    if (!first || !last || *last < *first || (total && *last >= *total) ||
        (!total && value.substr(slash + 1) != "*")) {
        return {};
    }
    return ByteRange{*first, *last, total};
}

std::string suggested_filename(std::string_view disposition) {
    std::string simple;
    while (!disposition.empty()) {
        const auto semicolon = disposition.find(';');
        if (semicolon == std::string_view::npos) {
            break;
        }
        disposition.remove_prefix(semicolon + 1);
        const auto equal = disposition.find('=');
        if (equal == std::string_view::npos || disposition.find(';') < equal) {
            continue;
        }
        const auto key = lower(trim(disposition.substr(0, equal)));
        auto rest = trim(disposition.substr(equal + 1));
        std::string value;
        if (rest.starts_with('"')) {
            rest.remove_prefix(1);
            bool escaped = false;
            while (!rest.empty()) {
                const auto character = rest.front();
                rest.remove_prefix(1);
                if (!escaped && character == '"') {
                    break;
                }
                if (!escaped && character == '\\') {
                    escaped = true;
                } else {
                    value += character;
                    escaped = false;
                }
            }
            disposition = rest;
        } else {
            const auto end = rest.find(';');
            value = trim(rest.substr(0, end));
            disposition = end == std::string_view::npos ? std::string_view{} : rest.substr(end);
        }
        if (key == "filename*") {
            const auto first = value.find('\'');
            const auto second = value.find('\'', first == std::string::npos ? first : first + 1);
            if (second != std::string::npos && lower(std::string_view(value).substr(0, first)) == "utf-8") {
                return percent_decode(std::string_view(value).substr(second + 1));
            }
        } else if (key == "filename") {
            simple = std::move(value);
        }
    }
    return simple;
}

std::pair<Response, std::string> read_text(Http& http, const Scope& scope, const Url& url,
                                           std::size_t limit, std::string accept) {
    return retry_transient([&] {
        std::string text;
        Request request;
        request.accept = accept;
        request.on_headers = [limit](const Headers& headers, const Url&) {
            if (headers.length && *headers.length > limit) {
                throw Error(Exit::unsupported, "The metadata response exceeded its size limit.");
            }
            if (!headers.encoding.empty() && headers.encoding != "identity") {
                throw Error(Exit::unsupported, "The server returned an unsupported metadata encoding.");
            }
            if (headers.status != 200) {
                throw Error(Exit::network, "The server returned incomplete metadata.");
            }
            return true;
        };
        request.on_data = [&](std::string_view bytes) {
            if (bytes.size() > limit - text.size()) {
                throw Error(Exit::unsupported, "The metadata response exceeded its size limit.");
            }
            text.append(bytes);
            return true;
        };
        auto response = http.request(scope, url, request);
        require_success(response.headers);
        return std::pair(std::move(response), std::move(text));
    });
}

}  // namespace drop
