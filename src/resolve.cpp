#include "resolve.hpp"

#include "discovery.hpp"
#include "platforms.hpp"
#include "streams.hpp"

#include <algorithm>
#include <format>
#include <tuple>

namespace drop {
namespace {

constexpr std::size_t probe_limit = 8192;
constexpr std::size_t page_limit = 2 * 1024 * 1024;

std::uint64_t area(const Candidate& candidate) {
    return static_cast<std::uint64_t>(candidate.width) * candidate.height;
}

std::string_view type_name(const Candidate& candidate) {
    switch (candidate.protocol) {
    case Protocol::hls: return "HLS";
    case Protocol::dash: return "DASH";
    case Protocol::file: return format_info(candidate.format).extension;
    }
    return {};
}

Response head(Http& http, const Scope& scope, const Url& url) {
    return retry_transient([&] {
        Request request;
        request.head = true;
        auto response = http.request(scope, url, request);
        if (response.headers.status != 405 && response.headers.status != 501) {
            require_success(response.headers);
        }
        return response;
    });
}

bool declared_file(const Headers& headers) {
    return headers.attachment() || format_hint(headers.type) != Format::unknown ||
        protocol_hint(headers.type) != Protocol::file;
}

bool declared_html(const Headers& headers) {
    return headers.type == "text/html" || headers.type == "application/xhtml+xml";
}

Resolution direct(const Url& original, const Response& response, Media media = {}) {
    auto candidate = make_candidate(response.url, response.headers.type);
    candidate.item = "1";
    candidate.authority = Authority::user_link;
    candidate.filename = suggested_filename(response.headers.disposition);
    candidate.size = response.headers.content_range ? response.headers.content_range->total
                                                     : response.headers.length;
    if (media.format != Format::unknown) {
        candidate.format = media.format;
        candidate.kind = format_info(media.format).kind;
        candidate.width = media.width;
        candidate.height = media.height;
    }
    return {"Direct HTTP", original, response.url, {}, {}, {std::move(candidate)}};
}

std::optional<Resolution> platform_file(const Url& original, const Response& response) {
    const auto& headers = response.headers;
    if (!headers.success() || declared_html(headers)) {
        return {};
    }
    if (headers.attachment()) {
        auto result = direct(original, response);
        result.candidates.front().authority = Authority::attachment;
        return result;
    }
    if ((original.text == response.url.text || format_hint({}, original.path) != Format::unknown) &&
        declared_file(headers)) {
        return direct(original, response);
    }
    return {};
}

Resolution platform_page(const Scope& scope, const Url& original, const Url& page,
                         std::string_view html) {
    auto found = html.empty() ? Discovered{} : discover_html(page, scope, html, false);
    std::erase_if(found.candidates, [](const auto& candidate) {
        return candidate.authority != Authority::download_link && candidate.authority != Authority::open_license;
    });
    const auto provider = platform_name(page.host).empty() ? platform_name(original.host) : platform_name(page.host);
    if (found.candidates.empty()) {
        throw Error(Exit::authorization, std::format("{} did not expose an authorized media download for this URL.",
            provider.empty() ? std::string_view{"The service"} : provider));
    }
    return {std::string(provider), original, page, std::move(found.title), {}, std::move(found.candidates)};
}

Resolution resolve_platform_page(Http& http, const Scope& scope, const Url& original, const Response& initial) {
    if (auto file = platform_file(original, initial)) {
        return std::move(*file);
    }
    if (!platform_page_host(initial.url.host)) {
        return platform_page(scope, original, initial.url, {});
    }

    return retry_transient([&] {
        std::string html;
        Request request;
        request.accept = "text/html, application/xhtml+xml";
        request.on_headers = [](const Headers& headers, const Url& page) {
            if (!platform_page_host(page.host) || !declared_html(headers) ||
                (!headers.encoding.empty() && headers.encoding != "identity")) {
                return false;
            }
            if (headers.length && *headers.length > page_limit) {
                throw Error(Exit::unsupported, "The webpage exceeded the metadata size limit.");
            }
            return true;
        };
        request.on_data = [&](std::string_view bytes) {
            if (bytes.size() > page_limit - html.size()) {
                throw Error(Exit::unsupported, "The webpage exceeded the metadata size limit.");
            }
            html.append(bytes);
            return true;
        };
        const auto page = http.request(scope, initial.url, request);
        require_success(page.headers);
        if (auto file = platform_file(original, page)) {
            return std::move(*file);
        }
        return platform_page(scope, original, page.url, html);
    });
}

std::pair<Response, std::string> probe(Http& http, const Scope& scope, const Response& initial) {
    return retry_transient([&] {
        std::string prefix;
        const auto limit = initial.headers.length && *initial.headers.length > 1
            ? std::min<std::uint64_t>(probe_limit, *initial.headers.length - 1) : probe_limit;
        Request request;
        request.range = std::format("0-{}", limit - 1);
        request.on_data = [&](std::string_view bytes) {
            prefix.append(bytes.substr(0, static_cast<std::size_t>(limit) - prefix.size()));
            return prefix.size() < limit;
        };
        auto response = http.request(scope, initial.url, request);
        if (response.headers.status == 416) {
            request.range.clear();
            prefix.clear();
            response = http.request(scope, initial.url, request);
        }
        require_success(response.headers);
        return std::pair(std::move(response), std::move(prefix));
    });
}

Resolution generic(Http& http, const Scope& scope, const Url& original, const Response& response,
                   std::string prefix) {
    const auto total = response.headers.content_range ? response.headers.content_range->total
                                                       : response.headers.length;
    if (total && *total > page_limit) {
        throw Error(Exit::unsupported, "The webpage exceeded the metadata size limit.");
    }
    auto page = response.url;
    if ((total && *total > prefix.size()) || response.stopped) {
        auto [downloaded, body] = read_text(http, scope, page, page_limit, "text/html, application/xhtml+xml");
        page = std::move(downloaded.url);
        prefix = std::move(body);
        if (platform_page_host(page.host)) {
            return platform_page(scope, original, page, prefix);
        }
    }
    auto found = discover_html(page, scope, prefix);
    rank_candidates(found.candidates);
    unsigned probes = 0;
    bool withheld = found.has_restrictions;
    for (auto& candidate : found.candidates) {
        if (candidate.authority != Authority::none) {
            continue;
        }
        withheld = true;
        if (probes >= 6) {
            continue;
        }
        ++probes;
        try {
            const auto metadata = head(http, scope, candidate.url);
            if (metadata.headers.success() && metadata.headers.attachment() &&
                !declared_html(metadata.headers) && !platform_page_host(metadata.url.host)) {
                candidate.url = metadata.url;
                candidate.authority = Authority::attachment;
                candidate.size = metadata.headers.length;
                candidate.filename = suggested_filename(metadata.headers.disposition);
            }
        } catch (const Error& error) {
            if (error.code == Exit::cancelled || error.code == Exit::rate_limit) {
                throw;
            }
        }
    }
    std::erase_if(found.candidates, [](const auto& candidate) { return candidate.authority == Authority::none; });
    if (found.candidates.empty()) {
        if (withheld) {
            throw Error(Exit::authorization, "The webpage did not offer permission to download its media.");
        }
        throw Error(Exit::unsupported, "No supported downloadable media was found.");
    }
    return {"Webpage", original, page, std::move(found.title), {}, std::move(found.candidates)};
}

}  // namespace

Candidate make_candidate(Url url, std::string mime) {
    Candidate result;
    result.format = format_hint(mime, url.path);
    result.kind = format_info(result.format).kind;
    result.protocol = protocol_hint(mime, url.path);
    result.mime = std::move(mime);
    result.url = std::move(url);
    return result;
}

namespace {

Resolution resolve_source(Http& http, const Scope& scope, const Url& url, bool info) {
    scope.allow(url);
    if (auto platform = resolve_platform(http, scope, url)) {
        return std::move(*platform);
    }
    const auto initial = head(http, scope, url);
    if (platform_page_host(url.host) || platform_page_host(initial.url.host)) {
        return resolve_platform_page(http, scope, url, initial);
    }
    if (initial.url.text != url.text) {
        if (auto platform = resolve_platform(http, scope, initial.url)) {
            platform->original = url;
            return std::move(*platform);
        }
    }
    if (declared_file(initial.headers)) {
        return direct(url, initial);
    }
    if (info && initial.headers.length && *initial.headers.length <= 1) {
        throw Error(Exit::unsupported, "No supported downloadable media was found.");
    }
    const auto [response, prefix] = probe(http, scope, initial);
    if (platform_page_host(response.url.host)) {
        return resolve_platform_page(http, scope, url, response);
    }
    const auto identified = sniff(prefix, response.headers.type);
    if (identified.format != Format::unknown || declared_file(response.headers) ||
        is_hls(prefix) || is_dash(prefix) ||
        (!is_html(prefix) && format_hint({}, response.url.path) != Format::unknown)) {
        auto result = direct(url, response, identified);
        if (is_hls(prefix)) {
            result.candidates.front().protocol = Protocol::hls;
        } else if (is_dash(prefix)) {
            result.candidates.front().protocol = Protocol::dash;
        }
        return result;
    }
    if (declared_html(response.headers) || is_html(prefix)) {
        return generic(http, scope, url, response, prefix);
    }
    throw Error(Exit::unsupported, "No supported downloadable media was found.");
}

}  // namespace

Resolution resolve(Http& http, const Scope& scope, const Url& url, bool info) {
    auto result = resolve_source(http, scope, url, info);
    expand_streams(http, scope, result);
    return result;
}

void rank_candidates(std::vector<Candidate>& candidates) {
    std::stable_sort(candidates.begin(), candidates.end(), [](const auto& left, const auto& right) {
        const auto score = [](const Candidate& media) {
            return std::tuple(media.relevance, area(media), media.height,
                              media.frame_rate.value_or(0), media.bitrate.value_or(0));
        };
        return score(left) > score(right);
    });
}

std::string describe(const Candidate& candidate) {
    std::string text = std::string(kind_name(candidate.kind));
    if (!type_name(candidate).empty()) {
        auto label = type_name(candidate);
        if (label.starts_with('.')) {
            label.remove_prefix(1);
        }
        text += " " + std::string(label);
    }
    if (candidate.width && candidate.height) {
        text += std::format(" {}x{}", candidate.width, candidate.height);
    } else if (candidate.height) {
        text += std::format(" {}p", candidate.height);
    }
    if (candidate.frame_rate) {
        text += std::format(" {:.3g} fps", *candidate.frame_rate);
    }
    if (candidate.duration) {
        text += std::format(" {:.1f} s", *candidate.duration);
    }
    if (candidate.size) {
        text += " " + bytes_label(*candidate.size);
    }
    if (!candidate.video_codec.empty()) {
        text += " " + display_text(candidate.video_codec, 60);
    }
    if (!candidate.audio_codec.empty()) {
        text += " " + display_text(candidate.audio_codec, 60);
    }
    const auto name = display_text(candidate.title.empty() ? candidate.filename : candidate.title);
    if (!name.empty()) {
        text += " | " + name;
    }
    return text;
}

}  // namespace drop
