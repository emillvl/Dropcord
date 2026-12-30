#include "resolve.hpp"

#include <algorithm>
#include <format>
#include <tuple>

namespace drop {
namespace {

constexpr std::size_t probe_limit = 8192;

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

Resolution resolve(Http& http, const Scope& scope, const Url& url, bool info) {
    scope.allow(url);
    if (platform_page_host(url.host)) {
        throw Error(Exit::unsupported, "This platform page has no supported authorized download interface.");
    }
    const auto initial = head(http, scope, url);
    if (platform_page_host(initial.url.host)) {
        throw Error(Exit::unsupported, "The link points to an unsupported platform page.");
    }
    if (declared_file(initial.headers)) {
        return direct(url, initial);
    }
    if (info && initial.headers.length && *initial.headers.length <= 1) {
        throw Error(Exit::unsupported, "No supported downloadable media was found.");
    }
    const auto [response, prefix] = probe(http, scope, initial);
    if (platform_page_host(response.url.host)) {
        throw Error(Exit::unsupported, "The link points to an unsupported platform page.");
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
    throw Error(Exit::unsupported, "No supported downloadable media was found.");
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
