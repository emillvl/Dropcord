#pragma once

#include "resolve.hpp"
#include "storage.hpp"

namespace drop {

struct Delivered {
    fs::path path;
    Media media;
};

using Progress = std::function<void(std::uint64_t, std::optional<std::uint64_t>)>;

Delivered download(Http& http, const Scope& scope, const Candidate& candidate,
                   const std::optional<fs::path>& destination, const Progress& progress = {});

}  // namespace drop
