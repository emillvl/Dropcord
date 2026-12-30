#include "media.hpp"

#include "common.hpp"

#include <algorithm>
#include <array>

namespace drop {
namespace {

constexpr FormatInfo formats[]{
    {Format::unknown, Kind::unknown, "", ""},
    {Format::jpeg, Kind::image, ".jpg", "image/jpeg"},
    {Format::png, Kind::image, ".png", "image/png"},
    {Format::apng, Kind::animation, ".png", "image/apng"},
    {Format::gif, Kind::animation, ".gif", "image/gif"},
    {Format::webp, Kind::image, ".webp", "image/webp"},
    {Format::animated_webp, Kind::animation, ".webp", "image/webp"},
    {Format::bmp, Kind::image, ".bmp", "image/bmp"},
    {Format::tiff, Kind::image, ".tif", "image/tiff"},
    {Format::avif, Kind::image, ".avif", "image/avif"},
    {Format::avifs, Kind::animation, ".avif", "image/avif"},
    {Format::heif, Kind::image, ".heif", "image/heif"},
    {Format::heic, Kind::image, ".heic", "image/heic"},
    {Format::mp4, Kind::video, ".mp4", "video/mp4"},
    {Format::mov, Kind::video, ".mov", "video/quicktime"},
    {Format::m4a, Kind::audio, ".m4a", "audio/mp4"},
    {Format::mkv, Kind::video, ".mkv", "video/x-matroska"},
    {Format::webm, Kind::video, ".webm", "video/webm"},
    {Format::webm_audio, Kind::audio, ".webm", "audio/webm"},
    {Format::avi, Kind::video, ".avi", "video/x-msvideo"},
    {Format::mpeg, Kind::video, ".mpeg", "video/mpeg"},
    {Format::ts, Kind::video, ".ts", "video/mp2t"},
    {Format::mp3, Kind::audio, ".mp3", "audio/mpeg"},
    {Format::wav, Kind::audio, ".wav", "audio/wav"},
    {Format::flac, Kind::audio, ".flac", "audio/flac"},
    {Format::aac, Kind::audio, ".aac", "audio/aac"},
    {Format::ogg, Kind::audio, ".ogg", "audio/ogg"},
    {Format::opus, Kind::audio, ".opus", "audio/opus"},
    {Format::ogv, Kind::video, ".ogv", "video/ogg"}
};

unsigned octet(std::string_view bytes, std::size_t offset) {
    return static_cast<unsigned char>(bytes[offset]);
}

std::uint64_t be(std::string_view bytes, std::size_t offset, std::size_t count) {
    std::uint64_t value = 0;
    for (std::size_t index = 0; index < count; ++index) {
        value = (value << 8) | octet(bytes, offset + index);
    }
    return value;
}

std::uint64_t le(std::string_view bytes, std::size_t offset, std::size_t count) {
    std::uint64_t value = 0;
    for (std::size_t index = count; index > 0; --index) {
        value = (value << 8) | octet(bytes, offset + index - 1);
    }
    return value;
}

bool at(std::string_view bytes, std::size_t offset, std::string_view signature) {
    return offset <= bytes.size() && bytes.substr(offset).starts_with(signature);
}

Format iso_brand(std::string_view bytes, std::string_view mime) {
    const auto limit = std::min<std::size_t>(static_cast<std::size_t>(be(bytes, 0, 4)), bytes.size());
    const auto major = bytes.substr(8, 4);
    bool heif = false;
    for (std::size_t index = 8; index + 4 <= limit; index += 4) {
        if (index == 12) {
            continue;
        }
        const auto brand = bytes.substr(index, 4);
        if (brand == "avis") {
            return Format::avifs;
        }
        if (brand == "avif") {
            return Format::avif;
        }
        if (brand == "heic" || brand == "heix" || brand == "hevc" || brand == "hevx") {
            return Format::heic;
        }
        heif = heif || brand == "mif1" || brand == "msf1";
    }
    if (heif) {
        return Format::heif;
    }
    if (major == "qt  ") {
        return Format::mov;
    }
    if (major == "M4A " || major == "M4B " || mime == "audio/mp4" || mime == "audio/x-m4a") {
        return Format::m4a;
    }
    return Format::mp4;
}

Media sniff_png(std::string_view bytes) {
    if (be(bytes, 8, 4) != 13 || bytes.substr(12, 4) != "IHDR") {
        return {};
    }
    Media media{Format::png, static_cast<unsigned>(be(bytes, 16, 4)),
                static_cast<unsigned>(be(bytes, 20, 4))};
    if (media.width == 0 || media.height == 0) {
        return {};
    }
    std::size_t offset = 8;
    while (bytes.size() - offset >= 12) {
        const auto length = be(bytes, offset, 4);
        const auto type = bytes.substr(offset + 4, 4);
        if (type == "acTL" && length == 8) {
            media.format = Format::apng;
            break;
        }
        if (type == "IDAT" || length > bytes.size() - offset - 12) {
            break;
        }
        offset += static_cast<std::size_t>(length) + 12;
    }
    return media;
}

bool mpeg_audio_frame(std::string_view bytes, std::size_t position) {
    if (bytes.size() - position < 4) {
        return false;
    }
    const auto flags = octet(bytes, position + 1);
    const auto rates = octet(bytes, position + 2);
    return octet(bytes, position) == 255 && (flags & 0xe0) == 0xe0 &&
        (flags & 0x18) != 0x08 && (flags & 0x06) == 0x02 &&
        (rates >> 4) != 0x0f && (rates & 0x0c) != 0x0c;
}

bool aac_frame(std::string_view bytes, std::size_t position) {
    return bytes.size() - position >= 7 && octet(bytes, position) == 255 &&
        (octet(bytes, position + 1) & 0xf6) == 0xf0 &&
        (octet(bytes, position + 2) & 0x3c) != 0x3c;
}

std::optional<std::size_t> id3_length(std::string_view bytes) {
    if (!bytes.starts_with("ID3")) {
        return 0;
    }
    if (bytes.size() < 10 || octet(bytes, 3) < 2 || octet(bytes, 3) > 4) {
        return {};
    }
    std::size_t tag = 0;
    for (std::size_t index = 6; index < 10; ++index) {
        const auto byte = octet(bytes, index);
        if (byte >= 128) {
            return {};
        }
        tag = (tag << 7) | byte;
    }
    return tag + ((octet(bytes, 3) == 4 && (octet(bytes, 5) & 0x10)) ? 20 : 10);
}

bool iso_container(std::string_view type) {
    constexpr std::string_view containers[]{"moov", "trak", "mdia", "minf", "stbl", "moof", "traf"};
    return std::ranges::find(containers, type) != std::end(containers);
}

struct IsoBoxes {
    bool movie = false;
    bool data = false;
    bool fragment = false;
    bool picture = false;
    bool video_track = false;
    bool audio_track = false;
    unsigned budget = 400000;
};

void validate_iso(const ReadAt& read, std::uint64_t first, std::uint64_t end, IsoBoxes& boxes,
                  unsigned depth, bool sample_entries = false) {
    if (depth > 12) {
        throw Error(Exit::media, "The media container exceeds its nesting limit.");
    }
    while (first < end) {
        if (end - first < 8 || boxes.budget-- == 0) {
            throw Error(Exit::media, "Invalid or excessively complex media container.");
        }
        const auto header = read(first, static_cast<std::size_t>(std::min<std::uint64_t>(end - first, 16)));
        if (header.size() < 8) {
            throw Error(Exit::media, "The media container is truncated.");
        }
        const auto type = std::string_view(header).substr(4, 4);
        std::uint64_t extent = be(header, 0, 4);
        std::uint64_t header_size = 8;
        if (extent == 1 && header.size() >= 16) {
            extent = be(header, 8, 8);
            header_size = 16;
        } else if (extent == 0) {
            extent = end - first;
        }
        if (extent < header_size || extent > end - first) {
            throw Error(Exit::media, "The media container is truncated or malformed.");
        }
        if (type == "pssh" || type == "senc" || type == "sinf" ||
            (sample_entries && (type == "encv" || type == "enca" || type == "encs" || type == "drms"))) {
            throw Error(Exit::authorization, "The media container declares protected tracks.");
        }
        if (depth == 0) {
            boxes.movie = boxes.movie || type == "moov";
            boxes.fragment = boxes.fragment || type == "moof";
            boxes.data = boxes.data || (type == "mdat" && extent > header_size);
            boxes.picture = boxes.picture || type == "meta";
        }
        if (iso_container(type)) {
            validate_iso(read, first + header_size, first + extent, boxes, depth + 1);
        } else if (type == "stsd" && extent >= header_size + 8) {
            validate_iso(read, first + header_size + 8, first + extent, boxes, depth + 1, true);
        } else if (type == "hdlr" && extent >= header_size + 12) {
            const auto handler = read(first + header_size + 8, 4);
            boxes.video_track = boxes.video_track || handler == "vide";
            boxes.audio_track = boxes.audio_track || handler == "soun";
        }
        first += extent;
    }
}

bool valid_ogg_end(std::string_view tail) {
    auto position = tail.size();
    while (position > 0) {
        position = tail.rfind("OggS", position - 1);
        if (position == std::string_view::npos || tail.size() - position < 27) {
            return false;
        }
        const auto page = tail.substr(position);
        const auto count = octet(page, 26);
        if (octet(page, 4) == 0 && (octet(page, 5) & 4) != 0 && page.size() >= 27 + count) {
            std::size_t length = 27 + count;
            for (unsigned index = 0; index < count; ++index) {
                length += octet(page, 27 + index);
            }
            if (length == page.size()) {
                return true;
            }
        }
    }
    return false;
}

void validate_transport(const ReadAt& read, std::uint64_t size) {
    constexpr std::size_t packet = 188;
    if (size % packet != 0) {
        throw Error(Exit::media, "The transport stream ends in an incomplete packet.");
    }
    for (std::uint64_t offset = 0; offset < size;) {
        check_cancelled();
        const auto bytes = read(offset, static_cast<std::size_t>(std::min<std::uint64_t>(size - offset, packet * 512)));
        for (std::size_t start = 0; start < bytes.size(); start += packet) {
            if (octet(bytes, start) != 0x47) {
                throw Error(Exit::media, "The transport stream contains a damaged packet.");
            }
            if ((octet(bytes, start + 3) & 0xc0) != 0) {
                throw Error(Exit::authorization, "The transport stream contains scrambled packets.");
            }
        }
        offset += bytes.size();
    }
}

}  // namespace

const FormatInfo& format_info(Format format) {
    return formats[static_cast<std::size_t>(format)];
}

std::string_view kind_name(Kind kind) {
    constexpr std::string_view names[]{"unknown", "image", "animation", "video", "audio"};
    return names[static_cast<std::size_t>(kind)];
}

Format format_hint(std::string_view mime, std::string_view path) {
    if (!mime.empty()) {
        for (const auto& entry : formats) {
            if (mime == entry.mime) {
                return entry.format;
            }
        }
        if (mime == "audio/x-wav" || mime == "audio/vnd.wave") {
            return Format::wav;
        }
        if (mime == "image/pjpeg") {
            return Format::jpeg;
        }
        if (mime == "audio/x-m4a") {
            return Format::m4a;
        }
        if (mime == "application/ogg") {
            return Format::ogg;
        }
    }
    const auto dot = path.find_last_of('.');
    const auto slash = path.find_last_of('/');
    if (dot == std::string_view::npos || (slash != std::string_view::npos && dot < slash)) {
        return Format::unknown;
    }
    const auto extension = lower(path.substr(dot));
    for (const auto& entry : formats) {
        if (extension == entry.extension) {
            return entry.format;
        }
    }
    if (extension == ".jpeg" || extension == ".jfif") {
        return Format::jpeg;
    }
    if (extension == ".tiff") {
        return Format::tiff;
    }
    if (extension == ".mpg") {
        return Format::mpeg;
    }
    return extension == ".apng" ? Format::apng : Format::unknown;
}

Protocol protocol_hint(std::string_view mime, std::string_view path) {
    if (mime == "application/vnd.apple.mpegurl" || mime == "application/x-mpegurl" ||
        mime == "audio/mpegurl" || mime == "audio/x-mpegurl" || lower(path).ends_with(".m3u8")) {
        return Protocol::hls;
    }
    return mime == "application/dash+xml" || lower(path).ends_with(".mpd")
        ? Protocol::dash : Protocol::file;
}

Media sniff(std::string_view bytes, std::string_view mime) {
    using namespace std::string_view_literals;
    if (bytes.size() >= 33 && bytes.starts_with("\x89PNG\r\n\x1a\n"sv)) {
        return sniff_png(bytes);
    }
    if (bytes.size() >= 12 && bytes.starts_with("\xff\xd8\xff"sv)) {
        return {Format::jpeg};
    }
    if (bytes.size() >= 13 && (bytes.starts_with("GIF87a") || bytes.starts_with("GIF89a"))) {
        return {Format::gif, static_cast<unsigned>(le(bytes, 6, 2)),
                static_cast<unsigned>(le(bytes, 8, 2))};
    }
    if (bytes.size() >= 16 && bytes.starts_with("RIFF")) {
        if (at(bytes, 8, "WEBP")) {
            if (bytes.size() >= 30 && at(bytes, 12, "VP8X")) {
                return {(octet(bytes, 20) & 2) ? Format::animated_webp : Format::webp,
                         static_cast<unsigned>(le(bytes, 24, 3) + 1),
                         static_cast<unsigned>(le(bytes, 27, 3) + 1)};
            }
            if (at(bytes, 12, "VP8 ") || at(bytes, 12, "VP8L")) {
                return {Format::webp};
            }
        }
        if (at(bytes, 8, "WAVE")) {
            return {Format::wav};
        }
        if (at(bytes, 8, "AVI ")) {
            return {Format::avi};
        }
    }
    if (bytes.size() >= 26 && bytes.starts_with("BM") && le(bytes, 10, 4) >= 14 &&
        le(bytes, 14, 4) >= 12) {
        return {Format::bmp};
    }
    if (bytes.size() >= 8 && (bytes.starts_with("II*\0"sv) || bytes.starts_with("MM\0*"sv))) {
        return {Format::tiff};
    }
    if (bytes.size() >= 16 && at(bytes, 4, "ftyp") && be(bytes, 0, 4) >= 16) {
        return {iso_brand(bytes, mime)};
    }
    if (bytes.size() >= 16 && at(bytes, 4, "moov")) {
        return {Format::mov};
    }
    if (bytes.size() >= 16 && bytes.starts_with("\x1a\x45\xdf\xa3"sv)) {
        const auto header = bytes.substr(0, 4096);
        if (header.find("\x42\x82\x84webm"sv) != std::string_view::npos) {
            return {mime == "audio/webm" ? Format::webm_audio : Format::webm};
        }
        if (header.find("\x42\x82\x88matroska"sv) != std::string_view::npos) {
            return {Format::mkv};
        }
    }
    if (bytes.size() >= 12) {
        const auto start_code = be(bytes, 0, 4);
        if (start_code == 0x000001ba || start_code == 0x000001b3) {
            return {Format::mpeg};
        }
    }
    if (bytes.size() >= 377 && octet(bytes, 0) == 0x47 && octet(bytes, 188) == 0x47 &&
        octet(bytes, 376) == 0x47) {
        return {Format::ts};
    }
    if (bytes.size() >= 27 && bytes.starts_with("OggS") && octet(bytes, 4) == 0) {
        const auto start = 27 + octet(bytes, 26);
        if (at(bytes, start, "OpusHead")) {
            return {Format::opus};
        }
        if (at(bytes, start, "\x80theora"sv)) {
            return {Format::ogv};
        }
        if (at(bytes, start, "\x01vorbis"sv) || at(bytes, start, "\x7f" "FLAC"sv) ||
            at(bytes, start, "Speex   ")) {
            return {Format::ogg};
        }
    }
    if (bytes.size() >= 42 && bytes.starts_with("fLaC") && (octet(bytes, 4) & 127) == 0 &&
        be(bytes, 5, 3) == 34) {
        return {Format::flac};
    }
    if (const auto start = id3_length(bytes); start && *start <= bytes.size()) {
        if (mpeg_audio_frame(bytes, *start)) {
            return {Format::mp3};
        }
        if (aac_frame(bytes, *start)) {
            return {Format::aac};
        }
    }
    return {};
}

bool is_html(std::string_view bytes) {
    bytes = trim(bytes);
    if (bytes.starts_with("\xef\xbb\xbf")) {
        bytes = trim(bytes.substr(3));
    }
    const auto prefix = lower(bytes.substr(0, 256));
    return prefix.starts_with("<!doctype html") || prefix.starts_with("<html") ||
        prefix.starts_with("<head") || prefix.starts_with("<body") || prefix.starts_with("<!--") ||
        prefix.starts_with("<main") || prefix.starts_with("<article") || prefix.starts_with("<meta") ||
        prefix.starts_with("<title") || prefix.starts_with("<video") || prefix.starts_with("<audio") ||
        prefix.starts_with("<a ") || prefix.starts_with("<script") || prefix.starts_with("<figure") ||
        prefix.starts_with("<img");
}

bool is_hls(std::string_view bytes) {
    return trim(bytes).starts_with("#EXTM3U");
}

bool is_dash(std::string_view bytes) {
    return bytes.substr(0, 4096).find("<MPD") != std::string_view::npos;
}

Media validate_media(const ReadAt& read, std::uint64_t size, std::string_view mime) {
    using namespace std::string_view_literals;
    const auto prefix = read(0, static_cast<std::size_t>(std::min<std::uint64_t>(size, 65536)));
    auto media = sniff(prefix, mime);
    if (media.format == Format::unknown) {
        const auto tag = id3_length(prefix);
        if (tag && *tag > 0 && *tag < size) {
            const auto frame = read(*tag, static_cast<std::size_t>(std::min<std::uint64_t>(size - *tag, 16)));
            if (mpeg_audio_frame(frame, 0)) {
                media.format = Format::mp3;
            } else if (aac_frame(frame, 0)) {
                media.format = Format::aac;
            }
        }
    }
    if (media.format == Format::unknown) {
        throw Error(Exit::media, "The response is an error page or does not contain supported media.");
    }
    const auto invalid = [] { throw Error(Exit::media, "The media file is truncated or malformed."); };
    switch (media.format) {
    case Format::png:
    case Format::apng:
        if (size < 45 || read(size - 12, 12) != "\x00\x00\x00\x00IEND\xae\x42\x60\x82"sv) {
            invalid();
        }
        break;
    case Format::jpeg: {
        const auto length = static_cast<std::size_t>(std::min<std::uint64_t>(size, 4096));
        if (read(size - length, length).rfind("\xff\xd9"sv) == std::string::npos) {
            invalid();
        }
        break;
    }
    case Format::gif:
        if (size < 15 || read(size - 1, 1) != ";" || media.width == 0 || media.height == 0) {
            invalid();
        }
        break;
    case Format::webp:
    case Format::animated_webp:
    case Format::wav:
    case Format::avi: {
        std::uint64_t offset = 0;
        do {
            const auto chunk = read(offset, static_cast<std::size_t>(std::min<std::uint64_t>(size - offset, 12)));
            if (chunk.size() != 12 || !chunk.starts_with("RIFF") || le(chunk, 4, 4) < 4) {
                invalid();
            }
            const auto extent = le(chunk, 4, 4) + 8;
            if (extent > size - offset ||
                (offset > 0 && (media.format != Format::avi || !at(chunk, 8, "AVIX")))) {
                invalid();
            }
            offset += extent;
        } while (offset < size);
        break;
    }
    case Format::bmp:
        if (le(prefix, 2, 4) != size || le(prefix, 10, 4) >= size) {
            invalid();
        }
        break;
    case Format::tiff: {
        const auto offset = prefix.starts_with("II") ? le(prefix, 4, 4) : be(prefix, 4, 4);
        if (offset < 8 || offset >= size) {
            invalid();
        }
        break;
    }
    case Format::mp4:
    case Format::m4a:
    case Format::mov:
    case Format::avif:
    case Format::avifs:
    case Format::heif:
    case Format::heic: {
        IsoBoxes boxes;
        validate_iso(read, 0, size, boxes, 0);
        const auto kind = format_info(media.format).kind;
        if (kind == Kind::image || kind == Kind::animation) {
            if (!boxes.picture && !boxes.movie) {
                invalid();
            }
        } else if (!(boxes.movie && boxes.data && (boxes.video_track || boxes.audio_track))) {
            invalid();
        } else if (media.format != Format::mov) {
            media.format = boxes.video_track ? Format::mp4 : Format::m4a;
        }
        break;
    }
    case Format::ogg:
    case Format::ogv:
    case Format::opus: {
        const auto length = static_cast<std::size_t>(std::min<std::uint64_t>(size, 65536));
        if (!valid_ogg_end(read(size - length, length))) {
            invalid();
        }
        break;
    }
    case Format::ts:
        validate_transport(read, size);
        break;
    default:
        break;
    }
    return media;
}

void validate_fragment(const ReadAt& read, std::uint64_t size, bool initialization) {
    IsoBoxes boxes;
    validate_iso(read, 0, size, boxes, 0);
    if (initialization ? !(boxes.movie && (boxes.video_track || boxes.audio_track))
                       : !(boxes.fragment && boxes.data)) {
        throw Error(Exit::media, "The stream did not contain a complete fragmented MP4 segment.");
    }
}

}  // namespace drop
