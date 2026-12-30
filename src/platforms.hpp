#pragma once

#include "resolve.hpp"

namespace drop {

std::optional<Resolution> resolve_platform(Http& http, const Scope& scope, const Url& url);

}  // namespace drop
