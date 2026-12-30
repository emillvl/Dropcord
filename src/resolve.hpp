#pragma once

#include "http.hpp"
#include "media.hpp"

#include <vector>

namespace drop {

enum class Authority { none, user_link, download_link, open_license, source_api, attachment };

struct Segment {
    Url url;
    std::optional<ByteRange> range;
    bool initialization = false;
};

struct Candidate {
    Url url;
    std::string item;
    std::string title;
    std::string filename;
    std::string mime;
    std::string video_codec;
    std::string audio_codec;
    std::string license;
    std::string credit;
    std::string expires;
    Format format = Format::unknown;
    Kind kind = Kind::unknown;
    Protocol protocol = Protocol::file;
    Authority authority = Authority::none;
    unsigned width = 0;
    unsigned height = 0;
    std::optional<double> frame_rate;
    std::optional<double> duration;
    std::optional<std::uint64_t> size;
    std::optional<std::uint64_t> bitrate;
    int relevance = 0;
    std::vector<Segment> segments;
    std::vector<Segment> audio_segments;
};

struct Resolution {
    std::string source;
    Url original;
    Url canonical;
    std::string title;
    std::string identifier;
    std::vector<Candidate> candidates;
};

Candidate make_candidate(Url url, std::string mime = {});
Resolution resolve(Http& http, const Scope& scope, const Url& url, bool info);
void rank_candidates(std::vector<Candidate>& candidates);
std::string describe(const Candidate& candidate);

}  // namespace drop
