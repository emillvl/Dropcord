#include "streams.hpp"

namespace drop {

Url stream_url(const Url& base, const Scope& scope, std::string_view value) {
    try {
        auto result = base.resolve(value);
        scope.allow(result);
        if (base.scheme == "https" && result.scheme != "https") {
            throw Error(Exit::authorization, "The stream refers to media on an insecure connection.");
        }
        if (platform_page_host(result.host)) {
            throw Error(Exit::authorization, "The stream points to an unsupported platform page.");
        }
        return result;
    } catch (const Error& error) {
        if (error.code == Exit::usage) {
            throw Error(Exit::media, "The manifest contains an invalid resource URL.");
        }
        throw;
    }
}

void expand_streams(Http& http, const Scope& scope, Resolution& resolution) {
    std::vector<Candidate> usable;
    std::exception_ptr failure;
    unsigned manifests = 0;
    for (auto& candidate : resolution.candidates) {
        if (candidate.protocol == Protocol::file) {
            usable.push_back(std::move(candidate));
            continue;
        }
        if (++manifests > 12) {
            continue;
        }
        try {
            auto variants = candidate.protocol == Protocol::hls
                ? resolve_hls(http, scope, candidate) : resolve_dash(http, scope, candidate);
            for (auto& variant : variants) {
                usable.push_back(std::move(variant));
            }
        } catch (const Error& error) {
            if (error.code == Exit::cancelled || error.code == Exit::rate_limit) {
                throw;
            }
            if (!failure || error.code == Exit::authorization) {
                failure = std::current_exception();
            }
        }
    }
    if (usable.empty()) {
        if (failure) {
            std::rethrow_exception(failure);
        }
        throw Error(Exit::unsupported, "No supported downloadable media was found.");
    }
    resolution.candidates = std::move(usable);
}

}  // namespace drop
