#include "streams.hpp"

#include "metadata.hpp"

#include <windows.h>
#include <shlwapi.h>
#include <xmllite.h>
#include <wrl/client.h>

#include <algorithm>
#include <cmath>
#include <format>
#include <map>

namespace drop {
namespace {

using Microsoft::WRL::ComPtr;

struct Element {
    std::string name;
    std::string text;
    std::map<std::string, std::string, std::less<>> attrs;
    std::vector<Element> children;

    std::string_view attr(std::string_view key) const {
        const auto entry = attrs.find(key);
        return entry == attrs.end() ? std::string_view{} : entry->second;
    }

    const Element* child(std::string_view tag) const {
        const auto found = std::ranges::find(children, tag, &Element::name);
        return found == children.end() ? nullptr : &*found;
    }
};

std::string local_name(IXmlReader& xml) {
    const wchar_t* data = nullptr;
    UINT length = 0;
    if (FAILED(xml.GetLocalName(&data, &length)) || !data) {
        throw Error(Exit::media, "Invalid DASH element name.");
    }
    return utf8(std::wstring_view(data, length));
}

std::string xml_value(IXmlReader& xml) {
    const wchar_t* data = nullptr;
    UINT length = 0;
    if (FAILED(xml.GetValue(&data, &length)) || !data) {
        throw Error(Exit::media, "Invalid DASH element value.");
    }
    return utf8(std::wstring_view(data, length));
}

Element document(std::string_view input) {
    ComPtr<IStream> stream;
    stream.Attach(SHCreateMemStream(reinterpret_cast<const BYTE*>(input.data()), static_cast<UINT>(input.size())));
    ComPtr<IXmlReader> xml;
    if (!stream || FAILED(CreateXmlReader(__uuidof(IXmlReader),
            reinterpret_cast<void**>(xml.GetAddressOf()), nullptr)) ||
        FAILED(xml->SetProperty(XmlReaderProperty_DtdProcessing, DtdProcessing_Prohibit)) ||
        FAILED(xml->SetProperty(XmlReaderProperty_MaxElementDepth, 32)) ||
        FAILED(xml->SetInput(stream.Get()))) {
        throw Error(Exit::internal, "Could not initialize the Windows DASH parser.");
    }
    Element root;
    std::vector<Element*> stack{&root};
    XmlNodeType type{};
    std::size_t nodes = 0;
    HRESULT status = S_OK;
    while ((status = xml->Read(&type)) == S_OK) {
        if (++nodes > 50000) {
            throw Error(Exit::unsupported, "The DASH manifest exceeds its complexity limit.");
        }
        if (type == XmlNodeType_Element) {
            auto name = local_name(*xml.Get());
            if (name == "ContentProtection" || name == "pssh" || name == "default_KID") {
                throw Error(Exit::authorization, "The DASH manifest declares protected media.");
            }
            const auto empty = xml->IsEmptyElement() != FALSE;
            auto& element = stack.back()->children.emplace_back();
            element.name = std::move(name);
            for (auto attr = xml->MoveToFirstAttribute(); attr == S_OK; attr = xml->MoveToNextAttribute()) {
                const wchar_t* ns = nullptr;
                UINT length = 0;
                if (SUCCEEDED(xml->GetNamespaceUri(&ns, &length)) && ns &&
                    std::wstring_view(ns, length) == L"http://www.w3.org/1999/xlink") {
                    throw Error(Exit::unsupported, "Remote DASH elements are unsupported.");
                }
                element.attrs.emplace(local_name(*xml.Get()), xml_value(*xml.Get()));
            }
            xml->MoveToElement();
            if (!empty) {
                stack.push_back(&element);
            }
        } else if (type == XmlNodeType_EndElement && stack.size() > 1) {
            stack.pop_back();
        } else if (type == XmlNodeType_Text || type == XmlNodeType_CDATA) {
            stack.back()->text += xml_value(*xml.Get());
        }
    }
    if (status != S_FALSE || root.children.size() != 1 || root.children.front().name != "MPD") {
        throw Error(Exit::media, "The DASH manifest is malformed.");
    }
    return std::move(root.children.front());
}

Url base_url(const Url& root, const Scope& scope, const Element& element) {
    const auto* child = element.child("BaseURL");
    return child ? stream_url(root, scope, trim(child->text)) : root;
}

std::string_view inherited(const Element& primary, const Element& secondary, std::string_view key) {
    const auto value = primary.attr(key);
    return value.empty() ? secondary.attr(key) : value;
}

unsigned pixels(std::string_view value) {
    const auto found = number(value);
    return found && *found <= 1000000 ? static_cast<unsigned>(*found) : 0;
}

std::optional<ByteRange> range(std::string_view spec) {
    if (spec.empty()) {
        return {};
    }
    const auto dash = spec.find('-');
    const auto first = number(spec.substr(0, dash));
    const auto last = dash == std::string_view::npos ? std::nullopt : number(spec.substr(dash + 1));
    if (!first || !last || *last < *first || *last >= INT64_MAX) {
        throw Error(Exit::media, "The DASH manifest contains an invalid byte range.");
    }
    return ByteRange{*first, *last, {}};
}

std::string templated(std::string_view input, const Element& track, std::uint64_t index,
                     std::uint64_t timestamp) {
    std::string output;
    while (!input.empty()) {
        const auto dollar = input.find('$');
        output += input.substr(0, dollar);
        if (dollar == std::string_view::npos) {
            break;
        }
        input.remove_prefix(dollar + 1);
        const auto close = input.find('$');
        if (close == std::string_view::npos) {
            throw Error(Exit::media, "The DASH URL template is incomplete.");
        }
        const auto variable = input.substr(0, close);
        input.remove_prefix(close + 1);
        if (variable.empty()) {
            output += '$';
        } else if (variable == "RepresentationID" && !track.attr("id").empty()) {
            output += percent_encode(track.attr("id"));
        } else if (variable == "Bandwidth" && number(track.attr("bandwidth"))) {
            output += track.attr("bandwidth");
        } else if (variable == "Time") {
            output += std::to_string(timestamp);
        } else if (variable == "Number") {
            output += std::to_string(index);
        } else if (variable.starts_with("Number%0") && variable.ends_with('d')) {
            const auto width = number(variable.substr(8, variable.size() - 9));
            if (!width || *width > 12) {
                throw Error(Exit::unsupported, "Unsupported DASH URL template padding.");
            }
            output += std::format("{:0{}}", index, static_cast<unsigned>(*width));
        } else {
            throw Error(Exit::unsupported, "Unsupported DASH URL template variable.");
        }
        if (output.size() > 16384) {
            throw Error(Exit::unsupported, "A DASH URL exceeds the URL size limit.");
        }
    }
    return output;
}

std::vector<Segment> segment_list(const Url& base, const Scope& scope, const Element& list) {
    std::vector<Segment> result;
    if (const auto* initialization = list.child("Initialization")) {
        const auto source = initialization->attr("sourceURL");
        result.push_back({source.empty() ? base : stream_url(base, scope, source),
                          range(initialization->attr("range")), true});
    }
    for (const auto& item : list.children) {
        if (item.name != "SegmentURL") {
            continue;
        }
        const auto source = item.attr("media");
        const auto bytes = range(item.attr("mediaRange"));
        if (result.size() >= max_segments || (source.empty() && !bytes)) {
            throw Error(Exit::unsupported, "The DASH segment list is invalid or exceeds its size limit.");
        }
        result.push_back({source.empty() ? base : stream_url(base, scope, source), bytes, false});
    }
    return result;
}

std::vector<Segment> segment_template(const Url& base, const Scope& scope, const Element& primary,
                                      const Element& secondary, const Element& track,
                                      std::optional<double> duration) {
    const auto media = inherited(primary, secondary, "media");
    const auto init = inherited(primary, secondary, "initialization");
    if (media.empty() || init.empty()) {
        throw Error(Exit::unsupported, "DASH requires media and initialization segment templates.");
    }
    const auto scale = number(inherited(primary, secondary, "timescale")).value_or(1);
    const auto presentation_offset = number(inherited(primary, secondary, "presentationTimeOffset")).value_or(0);
    auto index = number(inherited(primary, secondary, "startNumber")).value_or(1);
    if (scale == 0 || scale > UINT32_MAX || index >= INT64_MAX || presentation_offset >= INT64_MAX) {
        throw Error(Exit::media, "Invalid DASH segment timing.");
    }
    const auto duration_ticks = duration ? *duration * static_cast<double>(scale) : 0.0;
    const auto period_end = duration_ticks > 0 && duration_ticks < static_cast<double>(INT64_MAX / 2)
        ? presentation_offset + static_cast<std::uint64_t>(std::ceil(duration_ticks)) : 0;
    std::vector<Segment> result{
        {stream_url(base, scope, templated(init, track, index, 0)), {}, true}
    };
    std::uint64_t timestamp = 0;
    const auto append = [&](std::uint64_t step, std::uint64_t copies) {
        if (step == 0 || copies == 0 || copies >= max_segments ||
            result.size() > max_segments - copies || index > INT64_MAX - copies ||
            copies > (UINT64_MAX - timestamp) / step) {
            throw Error(Exit::unsupported, "The DASH timeline exceeds its size or duration limit.");
        }
        for (std::uint64_t count = 0; count < copies; ++count) {
            auto resource = stream_url(base, scope, templated(media, track, index, timestamp));
            result.push_back({std::move(resource), {}, false});
            ++index;
            timestamp += step;
        }
    };
    const auto* timeline = primary.child("SegmentTimeline");
    if (!timeline) {
        timeline = secondary.child("SegmentTimeline");
    }
    if (timeline) {
        for (std::size_t item = 0; item < timeline->children.size(); ++item) {
            const auto& entry = timeline->children[item];
            if (entry.name != "S") {
                continue;
            }
            timestamp = number(entry.attr("t")).value_or(timestamp);
            const auto step = number(entry.attr("d")).value_or(0);
            const auto repeat = entry.attr("r");
            if (step == 0) {
                throw Error(Exit::media, "The DASH timeline has a segment without a duration.");
            }
            if (repeat == "-1") {
                const auto stop = item + 1 < timeline->children.size()
                    ? number(timeline->children[item + 1].attr("t")).value_or(0) : period_end;
                if (stop <= timestamp) {
                    throw Error(Exit::unsupported, "The DASH timeline has an unbounded repeat.");
                }
                append(step, 1 + (stop - timestamp - 1) / step);
            } else {
                const auto count = repeat.empty() ? std::optional<std::uint64_t>{0} : number(repeat);
                if (!count || *count >= max_segments) {
                    throw Error(Exit::media, "The DASH timeline has an invalid repeat count.");
                }
                append(step, *count + 1);
            }
        }
    } else {
        const auto step = number(inherited(primary, secondary, "duration")).value_or(0);
        if (step == 0 || period_end <= presentation_offset) {
            throw Error(Exit::unsupported, "The DASH template has no finite duration.");
        }
        timestamp = presentation_offset;
        append(step, 1 + (period_end - presentation_offset - 1) / step);
    }
    return result;
}

std::optional<double> frame_rate(std::string_view text) {
    const auto division = text.find('/');
    const auto numerator = number(text.substr(0, division));
    const auto denominator = division == std::string_view::npos ? std::optional<std::uint64_t>{1}
                                                                : number(text.substr(division + 1));
    if (numerator && denominator && *numerator > 0 && *denominator > 0) {
        return static_cast<double>(*numerator) / static_cast<double>(*denominator);
    }
    return {};
}

std::optional<Candidate> representation(const Scope& scope, const Url& base, const Element& set,
                                         const Element& rep, const Candidate& original,
                                         std::optional<double> duration) {
    const auto mime = lower(inherited(rep, set, "mimeType"));
    const auto kind = lower(set.attr("contentType"));
    const auto audio = mime.starts_with("audio/") || kind == "audio";
    if (!audio && !mime.starts_with("video/") && kind != "video") {
        return {};
    }
    auto track = original;
    track.size.reset();
    track.duration = duration;
    track.kind = audio ? Kind::audio : Kind::video;
    track.format = audio ? Format::m4a : Format::mp4;
    track.mime = mime.empty() ? std::string(format_info(track.format).mime) : mime;
    track.width = pixels(rep.attr("width"));
    track.height = pixels(rep.attr("height"));
    track.frame_rate = frame_rate(inherited(rep, set, "frameRate"));
    track.bitrate = number(rep.attr("bandwidth"));
    auto& codec = audio ? track.audio_codec : track.video_codec;
    codec = inherited(rep, set, "codecs");
    track.url = base_url(base, scope, rep);
    const auto* list = rep.child("SegmentList");
    if (!list) list = set.child("SegmentList");
    if (list) {
        track.segments = segment_list(track.url, scope, *list);
    } else {
        const auto* specific = rep.child("SegmentTemplate");
        const auto* generic = set.child("SegmentTemplate");
        const Element empty;
        if (specific || generic) {
            track.segments = segment_template(track.url, scope, specific ? *specific : empty,
                generic ? *generic : empty, rep, duration);
        } else if (rep.child("BaseURL") && format_hint({}, track.url.path) != Format::unknown) {
            track.protocol = Protocol::file;
            return track;
        }
    }
    if (track.segments.size() < 2 || !track.segments.front().initialization ||
        (!mime.empty() && mime != "audio/mp4" && mime != "video/mp4")) {
        return {};
    }
    return track;
}

}  // namespace

std::vector<Candidate> resolve_dash(Http& http, const Scope& scope, const Candidate& candidate) {
    auto [response, body] = read_text(http, scope, candidate.url, manifest_limit, "application/dash+xml, */*");
    const auto mpd = document(body);
    if (mpd.attr("type") == "dynamic") {
        throw Error(Exit::unsupported, "Live DASH manifests do not provide a finite download.");
    }
    const auto periods = std::ranges::count(mpd.children, std::string_view("Period"), &Element::name);
    const auto* period = mpd.child("Period");
    if (!period || periods != 1) {
        throw Error(Exit::unsupported, "DASH assembly requires a single static period.");
    }
    auto duration = iso_duration(period->attr("duration"));
    if (!duration) {
        duration = iso_duration(mpd.attr("mediaPresentationDuration"));
    }
    const auto base = base_url(base_url(response.url, scope, mpd), scope, *period);
    std::vector<Candidate> video;
    std::vector<Candidate> audio;
    bool audio_declared = false;
    bool main_audio = false;
    for (const auto& set : period->children) {
        if (set.name != "AdaptationSet") {
            continue;
        }
        const auto set_base = base_url(base, scope, set);
        const auto* role = set.child("Role");
        const auto preferred = role && role->attr("value") == "main";
        for (const auto& rep : set.children) {
            if (rep.name != "Representation") {
                continue;
            }
            audio_declared = audio_declared || set.attr("contentType") == "audio" ||
                inherited(rep, set, "mimeType").starts_with("audio/");
            auto track = representation(scope, set_base, set, rep, candidate, duration);
            if (!track) {
                continue;
            }
            if (track->kind == Kind::video) {
                video.push_back(std::move(*track));
            } else if (preferred || !main_audio) {
                if (preferred && !main_audio) {
                    audio.clear();
                    main_audio = true;
                }
                audio.push_back(std::move(*track));
            }
        }
    }
    if (video.empty() && audio.empty()) {
        throw Error(Exit::unsupported, "No supported clear DASH representation was found.");
    }
    if (video.empty()) {
        return audio;
    }
    if (audio_declared && audio.empty()) {
        throw Error(Exit::unsupported, "A declared DASH audio track is unavailable in a supported format.");
    }
    if (!audio.empty()) {
        const auto best = std::max_element(audio.begin(), audio.end(), [](const auto& left, const auto& right) {
            return left.bitrate.value_or(0) < right.bitrate.value_or(0);
        });
        for (auto& track : video) {
            if (track.protocol == Protocol::file) {
                track.segments.push_back({track.url, {}, false});
                track.protocol = Protocol::dash;
            }
            track.audio_codec = best->audio_codec;
            track.audio_segments = best->segments;
            if (track.audio_segments.empty()) {
                track.audio_segments.push_back({best->url, {}, false});
            }
        }
    }
    return video;
}

}  // namespace drop
