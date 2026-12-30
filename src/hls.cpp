#include "streams.hpp"

#include <algorithm>
#include <charconv>
#include <cmath>
#include <map>

namespace drop {
namespace {

using Attributes = std::map<std::string, std::string, std::less<>>;

Attributes list_attributes(std::string_view input) {
    Attributes result;
    while (!input.empty()) {
        const auto equal = input.find('=');
        if (equal == std::string_view::npos) {
            break;
        }
        const auto key = trim(input.substr(0, equal));
        input = trim(input.substr(equal + 1));
        std::size_t end = input.find(',');
        auto item = input.substr(0, end);
        if (input.starts_with('"')) {
            const auto closing = input.find('"', 1);
            if (closing == std::string_view::npos) {
                throw Error(Exit::media, "The HLS playlist contains an invalid attribute.");
            }
            item = input.substr(1, closing - 1);
            end = input.find(',', closing + 1);
        }
        result.emplace(key, trim(item));
        input = end == std::string_view::npos ? std::string_view{} : input.substr(end + 1);
    }
    return result;
}

std::string_view value(const Attributes& attrs, std::string_view key) {
    const auto position = attrs.find(key);
    return position == attrs.end() ? std::string_view{} : position->second;
}

std::optional<double> decimal(std::string_view text) {
    if (text.empty()) {
        return {};
    }
    double number = 0;
    const auto [end, error] = std::from_chars(text.data(), text.data() + text.size(), number);
    if (error != std::errc{} || end != text.data() + text.size() || !std::isfinite(number) || number < 0) {
        return {};
    }
    return number;
}

unsigned pixels(std::string_view text) {
    const auto result = number(text);
    return result && *result <= 1000000 ? static_cast<unsigned>(*result) : 0;
}

std::optional<ByteRange> byte_range(std::string_view data, const Segment* previous, const Url& url) {
    if (data.empty()) {
        return {};
    }
    const auto offset = data.find('@');
    const auto length = number(data.substr(0, offset));
    std::optional<std::uint64_t> first;
    if (offset != std::string_view::npos) {
        first = number(data.substr(offset + 1));
    } else if (previous && previous->range && previous->url.text == url.text &&
               previous->range->last < INT64_MAX) {
        first = previous->range->last + 1;
    }
    if (!first || !length || *length == 0 || *first >= INT64_MAX || *length > INT64_MAX - *first) {
        throw Error(Exit::media, "The HLS playlist contains an invalid byte range.");
    }
    return ByteRange{*first, *first + *length - 1, {}};
}

struct Variant {
    Url url;
    Attributes attributes;
};

struct Audio {
    Url url;
    std::string group;
    bool preferred;
};

struct Playlist {
    Url url;
    std::vector<Variant> variants;
    std::vector<Audio> audio;
    std::vector<Segment> segments;
    double duration = 0;
    bool ended = false;
};

Playlist parse(const Url& base, const Scope& scope, std::string_view input) {
    Playlist result;
    result.url = base;
    input = trim(input);
    if (input.starts_with("\xef\xbb\xbf")) {
        input.remove_prefix(3);
    }
    const auto end = input.find('\n');
    if (trim(input.substr(0, end)) != "#EXTM3U" || end == std::string_view::npos) {
        throw Error(Exit::media, "The HLS manifest is malformed.");
    }
    input.remove_prefix(end + 1);
    Attributes next_variant;
    std::string next_range;
    std::optional<double> next_duration;
    while (!input.empty()) {
        const auto newline = input.find('\n');
        const auto line = trim(input.substr(0, newline));
        input = newline == std::string_view::npos ? std::string_view{} : input.substr(newline + 1);
        if (line.empty()) {
            continue;
        }
        const auto colon = line.find(':');
        const auto tag = line.substr(0, colon);
        const auto data = colon == std::string_view::npos ? std::string_view{} : line.substr(colon + 1);
        if (tag == "#EXT-X-KEY" || tag == "#EXT-X-SESSION-KEY") {
            const auto protection = list_attributes(data);
            if (tag == "#EXT-X-SESSION-KEY" || value(protection, "METHOD") != "NONE" || protection.size() != 1) {
                throw Error(Exit::authorization, "The HLS playlist declares encrypted or protected media.");
            }
        } else if (tag == "#EXT-X-I-FRAMES-ONLY" || tag == "#EXT-X-DISCONTINUITY" || tag == "#EXT-X-GAP") {
            throw Error(Exit::unsupported, "This HLS playlist requires discontinuity or special track handling.");
        } else if (tag == "#EXT-X-STREAM-INF") {
            next_variant = list_attributes(data);
        } else if (tag == "#EXT-X-MEDIA") {
            const auto attrs = list_attributes(data);
            const auto reference = value(attrs, "URI");
            if (value(attrs, "TYPE") == "AUDIO" && !reference.empty()) {
                result.audio.push_back({stream_url(base, scope, reference),
                    std::string(value(attrs, "GROUP-ID")), value(attrs, "DEFAULT") == "YES"});
            }
        } else if (tag == "#EXTINF") {
            next_duration = decimal(trim(data.substr(0, data.find(','))));
            if (!next_duration) {
                throw Error(Exit::media, "The HLS playlist contains an invalid segment duration.");
            }
        } else if (tag == "#EXT-X-BYTERANGE") {
            next_range = data;
        } else if (tag == "#EXT-X-MAP") {
            const auto attrs = list_attributes(data);
            auto init = stream_url(base, scope, value(attrs, "URI"));
            auto range = byte_range(value(attrs, "BYTERANGE"), nullptr, init);
            if (!result.segments.empty()) {
                const auto& initial = result.segments.front();
                if (!initial.initialization || initial.url.text != init.text || initial.range != range) {
                    throw Error(Exit::unsupported, "The HLS initialization data changes between segments.");
                }
            } else {
                result.segments.push_back({std::move(init), range, true});
            }
        } else if (tag == "#EXT-X-ENDLIST") {
            result.ended = true;
        } else if (!line.starts_with('#')) {
            auto url = stream_url(base, scope, line);
            if (!next_variant.empty()) {
                if (result.variants.size() >= 100) {
                    throw Error(Exit::unsupported, "The HLS playlist declares too many representations.");
                }
                result.variants.push_back({std::move(url), std::move(next_variant)});
                next_variant.clear();
            } else if (next_duration && result.segments.size() < max_segments) {
                const auto prior = result.segments.empty() || result.segments.back().initialization
                    ? nullptr : &result.segments.back();
                auto range = byte_range(next_range, prior, url);
                result.segments.push_back({std::move(url), range, false});
                result.duration += *next_duration;
                next_duration.reset();
                next_range.clear();
            } else {
                throw Error(Exit::unsupported, "The HLS segment list is invalid or exceeds its size limit.");
            }
        }
    }
    if (!next_variant.empty() || next_duration ||
        (!result.variants.empty() && !result.segments.empty())) {
        throw Error(Exit::media, "The HLS playlist is incomplete or mixes incompatible playlist types.");
    }
    if (result.variants.empty() && (!result.ended || result.segments.empty() ||
        (result.segments.size() == 1 && result.segments.front().initialization))) {
        throw Error(Exit::unsupported, "HLS requires a finite media playlist with an end marker.");
    }
    return result;
}

Playlist fetch(Http& http, const Scope& scope, const Url& url) {
    auto [response, body] = read_text(http, scope, url, manifest_limit, "application/vnd.apple.mpegurl, */*");
    return parse(response.url, scope, body);
}

Candidate from_playlist(const Candidate& original, Playlist playlist) {
    auto output = original;
    output.url = std::move(playlist.url);
    output.segments = std::move(playlist.segments);
    output.duration = playlist.duration;
    output.size.reset();
    if (output.kind == Kind::unknown) {
        output.kind = Kind::video;
    }
    output.format = output.segments.front().initialization
        ? (output.kind == Kind::audio ? Format::m4a : Format::mp4) : Format::ts;
    return output;
}

void describe_variant(Candidate& output, const Attributes& attrs) {
    const auto resolution = value(attrs, "RESOLUTION");
    if (const auto separator = resolution.find('x'); separator != std::string_view::npos) {
        output.width = pixels(resolution.substr(0, separator));
        output.height = pixels(resolution.substr(separator + 1));
    }
    output.bitrate = number(value(attrs, "AVERAGE-BANDWIDTH"));
    if (!output.bitrate) output.bitrate = number(value(attrs, "BANDWIDTH"));
    output.frame_rate = decimal(value(attrs, "FRAME-RATE"));
    auto codecs = value(attrs, "CODECS");
    while (!codecs.empty()) {
        const auto comma = codecs.find(',');
        const auto codec = trim(codecs.substr(0, comma));
        if (codec.starts_with("mp4a") || codec.starts_with("ac-3") || codec.starts_with("ec-3") ||
            codec.starts_with("opus") || codec.starts_with("flac")) {
            output.audio_codec = codec;
        } else {
            output.video_codec = codec;
        }
        codecs = comma == std::string_view::npos ? std::string_view{} : codecs.substr(comma + 1);
    }
}

}  // namespace

std::vector<Candidate> resolve_hls(Http& http, const Scope& scope, const Candidate& original) {
    auto playlist = fetch(http, scope, original.url);
    if (playlist.variants.empty()) {
        return {from_playlist(original, std::move(playlist))};
    }
    std::stable_sort(playlist.variants.begin(), playlist.variants.end(), [](const auto& a, const auto& b) {
        return number(value(a.attributes, "BANDWIDTH")).value_or(0) >
               number(value(b.attributes, "BANDWIDTH")).value_or(0);
    });
    std::vector<Candidate> candidates;
    std::map<std::string, std::vector<Segment>, std::less<>> audio_cache;
    std::exception_ptr failure;
    unsigned processed = 0;
    for (const auto& variant : playlist.variants) {
        if (++processed > 8) {
            break;
        }
        try {
            auto media = fetch(http, scope, variant.url);
            if (!media.variants.empty()) {
                throw Error(Exit::unsupported, "Nested HLS master playlists are unsupported.");
            }
            auto output = from_playlist(original, std::move(media));
            describe_variant(output, variant.attributes);
            const auto group = value(variant.attributes, "AUDIO");
            const Audio* selected = nullptr;
            for (const auto& audio : playlist.audio) {
                if (audio.group == group && (!selected || audio.preferred)) {
                    selected = &audio;
                    if (audio.preferred) break;
                }
            }
            if (selected) {
                const auto [found, inserted] = audio_cache.try_emplace(selected->url.text);
                if (inserted) {
                    try {
                        auto audio = fetch(http, scope, selected->url);
                        if (!audio.variants.empty()) {
                            throw Error(Exit::unsupported, "The alternate HLS audio playlist is not a media track.");
                        }
                        found->second = std::move(audio.segments);
                    } catch (...) {
                        audio_cache.erase(found);
                        throw;
                    }
                }
                output.audio_segments = found->second;
            }
            candidates.push_back(std::move(output));
        } catch (const Error& error) {
            if (error.code == Exit::authorization || error.code == Exit::cancelled || error.code == Exit::rate_limit) {
                throw;
            }
            failure = std::current_exception();
        }
    }
    if (candidates.empty()) {
        if (failure) std::rethrow_exception(failure);
        throw Error(Exit::unsupported, "No usable HLS representation was found.");
    }
    return candidates;
}

}  // namespace drop
