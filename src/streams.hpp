#pragma once

#include "resolve.hpp"

namespace drop {

inline constexpr std::size_t max_segments = 4096;
inline constexpr std::size_t manifest_limit = 1024 * 1024;

Url stream_url(const Url& base, const Scope& scope, std::string_view value);
void expand_streams(Http& http, const Scope& scope, Resolution& resolution);
std::vector<Candidate> resolve_hls(Http& http, const Scope& scope, const Candidate& candidate);
std::vector<Candidate> resolve_dash(Http& http, const Scope& scope, const Candidate& candidate);

}  // namespace drop
