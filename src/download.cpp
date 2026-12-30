#include "download.hpp"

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

}  // namespace

Delivered download(Http& http, const Scope& scope, const Candidate& candidate,
                   const std::optional<fs::path>& destination, const Progress& progress) {
    if (candidate.protocol != Protocol::file) {
        throw Error(Exit::unsupported, "The source is a streaming manifest without a supported file representation.");
    }
    const auto directory = prepare_output(destination ? *destination : output_folder(candidate.kind));
    if (candidate.size) {
        check_space(directory, *candidate.size);
    }
    StageFile file(directory);
    const auto response = transfer(http, scope, candidate.url, file,
                                   {{}, candidate.authority == Authority::attachment, true}, progress);
    const auto media = validate_media(
        [&](std::uint64_t offset, std::size_t length) { return file.read(offset, length); },
        file.size(), response.headers.type);
    const auto& info = format_info(media.format);
    const auto final_directory = destination || info.kind == candidate.kind
        ? directory : prepare_output(output_folder(info.kind));
    auto path = file.finish(final_directory, safe_stem(filename(candidate, response)), info.extension);
    return {std::move(path), media};
}

}  // namespace drop
