#pragma once

#include "resolve.hpp"

namespace drop {

struct Discovered {
    std::string title;
    std::vector<Candidate> candidates;
    bool has_restrictions = false;
};

Discovered discover_html(const Url& page, const Scope& scope, std::string_view html,
                         bool use_page_license = true);
std::string html_text(std::string_view html);

}  // namespace drop
