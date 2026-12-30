#pragma once

#include <cstdint>
#include <functional>
#include <optional>
#include <string>
#include <string_view>

namespace drop {

enum class Kind { unknown, image, animation, video, audio };
enum class Format {
    unknown, jpeg, png, apng, gif, webp, animated_webp, bmp, tiff, avif, avifs, heif, heic,
    mp4, mov, m4a, mkv, webm, webm_audio, avi, mpeg, ts, mp3, wav, flac, aac, ogg, opus, ogv
};
enum class Protocol { file, hls, dash };

struct FormatInfo {
    Format format;
    Kind kind;
    std::string_view extension;
    std::string_view mime;
};

struct Media {
    Format format = Format::unknown;
    unsigned width = 0;
    unsigned height = 0;
};

const FormatInfo& format_info(Format format);
Format format_hint(std::string_view mime, std::string_view path = {});
Protocol protocol_hint(std::string_view mime, std::string_view path = {});
std::string_view kind_name(Kind kind);
Media sniff(std::string_view bytes, std::string_view mime = {});
bool is_html(std::string_view bytes);
bool is_hls(std::string_view bytes);
bool is_dash(std::string_view bytes);

using ReadAt = std::function<std::string(std::uint64_t offset, std::size_t length)>;
Media validate_media(const ReadAt& read, std::uint64_t size, std::string_view mime = {});
void validate_fragment(const ReadAt& read, std::uint64_t size, bool initialization);

}  // namespace drop
