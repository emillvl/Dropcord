#include "download.hpp"

#include "mux.hpp"

#include <algorithm>
#include <format>

namespace drop {
namespace {

constexpr std::size_t sniff_bytes = 65536;

bool strong_etag(std::string_view etag) {
    return etag.size() >= 2 && etag.size() <= 512 && etag.starts_with('"') && etag.ends_with('"');
}

bool reject_payload(std::string_view bytes) {
    const auto start = trim(bytes);
    return is_html(bytes) || start.starts_with('{') || start.starts_with('[') ||
        start.starts_with("<?xml") || start.starts_with("#EXTM3U") || start.starts_with("MZ") ||
        start.starts_with("\x7f" "ELF");
}

struct PieceOptions {
    std::optional<ByteRange> range;
    bool attachment_required = false;
    bool media_start = false;
};

Response transfer(Http& http, const Scope& scope, const Url& url, StageFile& file,
                  const PieceOptions& options, const Progress& progress) {
    const auto start = file.size();
    std::optional<std::uint64_t> known_size;
    std::string validator;
    Url target = url;

    return retry_transient([&] {
        auto offset = file.size() - start;
        const bool resume = !options.range && offset != 0 && known_size && offset < *known_size &&
                            strong_etag(validator);
        if (!resume) {
            file.truncate(start);
            offset = 0;
            target = url;
            known_size.reset();
            validator.clear();
        }
        Request request;
        request.metadata = false;
        if (options.range) {
            request.range = std::format("{}-{}", options.range->first, options.range->last);
        } else if (resume) {
            request.range = std::format("{}-", offset);
            request.if_range = validator;
        }

        std::string prefix;
        bool inspected = !options.media_start || resume;
        request.on_headers = [&](const Headers& headers, const Url& actual) {
            if (!headers.encoding.empty() && headers.encoding != "identity") {
                throw Error(Exit::unsupported, "The server returned an unsupported media encoding.");
            }
            if (options.attachment_required && !headers.attachment()) {
                throw Error(Exit::authorization, "The server no longer offers the file as a download.");
            }
            if (options.range) {
                if (headers.status != 206 || !headers.content_range ||
                    options.range->first != headers.content_range->first ||
                    options.range->last != headers.content_range->last) {
                    throw Error(Exit::network, "The server did not honor the media byte range.");
                }
                known_size = options.range->last - options.range->first + 1;
            } else if (resume && headers.status == 206) {
                if (!headers.content_range || headers.content_range->first != offset ||
                    headers.content_range->total != known_size ||
                    headers.content_range->last != *known_size - 1 ||
                    (!headers.etag.empty() && headers.etag != validator)) {
                    file.truncate(start);
                    throw Error(Exit::network, "The server returned an inconsistent resume response.", true);
                }
            } else if (headers.status == 200) {
                if (resume) {
                    file.truncate(start);
                    offset = 0;
                    inspected = !options.media_start;
                }
                known_size = headers.length;
                validator = headers.etag;
            } else {
                throw Error(Exit::network, "The server did not provide a complete media response.");
            }
            if (known_size && (headers.length && *headers.length != *known_size - offset)) {
                throw Error(Exit::network, "The server returned inconsistent media lengths.");
            }
            target = actual;
            check_space(file.directory(), known_size ? *known_size - offset : 1);
            return true;
        };
        request.on_data = [&](std::string_view bytes) {
            const auto received = file.size() - start;
            if (known_size && bytes.size() > *known_size - received) {
                throw Error(Exit::network, "The response exceeded its declared length.");
            }
            if (!inspected) {
                prefix.append(bytes.substr(0, sniff_bytes - prefix.size()));
                if (reject_payload(prefix)) {
                    throw Error(Exit::media, "The server returned a page or executable instead of media.");
                }
                inspected = sniff(prefix).format != Format::unknown;
                if (!inspected && prefix.size() == sniff_bytes) {
                    if (!prefix.starts_with("ID3")) {
                        throw Error(Exit::media, "The response does not begin with a supported media signature.");
                    }
                    inspected = true;
                }
            }
            file.append(bytes);
            if (progress) {
                progress(file.size() - start, known_size);
            }
            return true;
        };

        const auto response = http.request(scope, target, request);
        if (resume && response.headers.status == 416) {
            file.truncate(start);
            throw Error(Exit::network, "The server declined the resume range.", true);
        }
        require_success(response.headers);
        if (file.size() == start) {
            throw Error(Exit::media, "The server returned an empty media file.");
        }
        if (known_size && *known_size != file.size() - start) {
            throw Error(Exit::network, "The media transfer was truncated.", true);
        }
        return response;
    });
}

std::string filename(const Candidate& candidate, const Response& response) {
    const auto from_header = suggested_filename(response.headers.disposition);
    if (!from_header.empty()) {
        return from_header;
    }
    if (!candidate.filename.empty()) {
        return candidate.filename;
    }
    if (candidate.protocol != Protocol::file && !candidate.title.empty()) {
        return candidate.title;
    }
    const auto& path = response.url.path;
    const auto name = path.substr(path.find_last_of('/') + 1);
    return name.empty() ? candidate.title : percent_decode(name);
}

Media inspect_file(const StageFile& file, std::string_view mime) {
    return validate_media([&](std::uint64_t offset, std::size_t length) {
        return file.read(offset, length);
    }, file.size(), mime);
}

Media fetch_track(Http& http, const Scope& scope, const std::vector<Segment>& segments,
                  StageFile& file, std::string_view mime, const Progress& progress) {
    if (segments.empty()) {
        throw Error(Exit::unsupported, "The streaming representation did not provide any media segments.");
    }
    const auto fragmented = segments.front().initialization;
    Format type = Format::unknown;
    for (const auto& segment : segments) {
        const auto first = file.size();
        transfer(http, scope, segment.url, file, {segment.range, false, !fragmented},
                 [&](std::uint64_t received, std::optional<std::uint64_t>) {
                     if (progress) progress(first + received, {});
                 });
        const auto length = file.size() - first;
        const ReadAt read = [&](std::uint64_t offset, std::size_t count) {
            return file.read(first + offset, count);
        };
        if (fragmented) {
            validate_fragment(read, length, segment.initialization);
        } else {
            const auto media = validate_media(read, length, mime);
            if (type != Format::unknown && media.format != type) {
                throw Error(Exit::processing, "The streaming container changes between segments.");
            }
            type = media.format;
            if (segments.size() > 1 && type != Format::ts && type != Format::aac && type != Format::mp3) {
                throw Error(Exit::unsupported, "The stream requires remuxing between independent media files.");
            }
        }
    }
    return inspect_file(file, mime);
}

}  // namespace

Delivered download(Http& http, const Scope& scope, const Candidate& candidate,
                   const std::optional<fs::path>& destination, const Progress& progress) {
    const auto remux = !candidate.audio_segments.empty();
    const auto ffmpeg = remux ? ffmpeg_path() : fs::path{};
    const auto directory = prepare_output(destination ? *destination : output_folder(candidate.kind));
    if (candidate.size) {
        check_space(directory, *candidate.size);
    }
    StageFile file(directory);
    StageFile* completed = &file;
    std::optional<StageFile> muxed;
    auto response = Response{candidate.url, {}, false};
    Media media;
    if (candidate.protocol == Protocol::file) {
        response = transfer(http, scope, candidate.url, file,
                            {{}, candidate.authority == Authority::attachment, true}, progress);
        media = inspect_file(file, response.headers.type);
    } else {
        print(candidate.protocol == Protocol::hls ? "Assembling HLS media.\n" : "Assembling DASH media.\n");
        media = fetch_track(http, scope, candidate.segments, file, candidate.mime, progress);
        if (remux) {
            StageFile audio(directory);
            fetch_track(http, scope, candidate.audio_segments, audio, "audio/mp4", progress);
            check_space(directory, file.size() + audio.size());
            print("Combining the original media tracks without re-encoding.\n");
            muxed.emplace(directory);
            mux_tracks(ffmpeg, file, audio, *muxed);
            completed = &*muxed;
            media = inspect_file(*completed, "video/mp4");
        }
    }
    const auto& info = format_info(media.format);
    const auto final_directory = destination || info.kind == candidate.kind
        ? directory : prepare_output(output_folder(info.kind));
    auto path = completed->finish(final_directory, safe_stem(filename(candidate, response)), info.extension);
    return {std::move(path), media};
}

}  // namespace drop
