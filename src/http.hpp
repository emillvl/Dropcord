#pragma once

#include "common.hpp"

#include <curl/curl.h>

#include <functional>
#include <memory>
#include <utility>

namespace drop {

class Curl {
public:
    Curl();
    ~Curl();
    Curl(const Curl&) = delete;
    Curl& operator=(const Curl&) = delete;
};

struct Url {
    static Url parse(std::string_view text);
    Url resolve(std::string_view reference) const;
    std::string origin() const;
    bool local() const;

    std::string text;
    std::string scheme;
    std::string host;
    std::string port;
    std::string path;
};

bool host_is(std::string_view host, std::string_view domain);
bool playback_host(std::string_view host);
std::string_view platform_name(std::string_view host);
bool platform_page_host(std::string_view host);

struct Scope {
    explicit Scope(const Url& user_url);
    void allow(const Url& url) const;
    std::string local_origin;
};

struct ByteRange {
    std::uint64_t first;
    std::uint64_t last;
    std::optional<std::uint64_t> total;
    bool operator==(const ByteRange&) const = default;
};

struct Headers {
    unsigned status = 0;
    std::string type;
    std::string disposition;
    std::string location;
    std::string etag;
    std::string encoding;
    std::optional<std::uint64_t> length;
    std::optional<ByteRange> content_range;
    std::optional<unsigned> retry_after;
    bool has_length = false;

    bool success() const { return status >= 200 && status < 300; }
    bool attachment() const;
};

struct Request {
    bool head = false;
    bool metadata = true;
    std::string range;
    std::string if_range;
    std::string accept;
    std::function<bool(const Headers&, const Url&)> on_headers;
    std::function<bool(std::string_view)> on_data;
};

struct Response {
    Url url;
    Headers headers;
    bool stopped = false;
};

class Http {
public:
    Http();
    Response request(const Scope& scope, const Url& url, const Request& request = {});

private:
    std::unique_ptr<CURL, decltype(&curl_easy_cleanup)> easy_{nullptr, curl_easy_cleanup};
    std::unique_ptr<CURLM, decltype(&curl_multi_cleanup)> multi_{nullptr, curl_multi_cleanup};
};

void require_success(const Headers& headers);
std::optional<ByteRange> parse_content_range(std::string_view value);
std::string suggested_filename(std::string_view disposition);
std::pair<Response, std::string> read_text(Http& http, const Scope& scope, const Url& url,
                                           std::size_t limit, std::string accept = {});

template<class Operation>
auto retry_transient(Operation operation) -> decltype(operation()) {
    for (unsigned attempt = 0;; ++attempt) {
        try {
            return operation();
        } catch (const Error& error) {
            const auto seconds = error.retry_after.value_or(0);
            if (!error.transient || attempt >= 2 || seconds > 5) {
                throw;
            }
            const auto delay = seconds != 0 ? std::chrono::milliseconds(seconds * 1000)
                                            : std::chrono::milliseconds(250 * (1 << attempt));
            wait_or_cancel(delay);
        }
    }
}

}  // namespace drop
