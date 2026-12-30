#pragma once

#include "http.hpp"

#include <nlohmann/json_fwd.hpp>

namespace drop {

using Json = nlohmann::json;

Json parse_json(std::string_view text);
const Json& member(const Json& object, std::string_view key);
std::string json_text(const Json& value);
std::optional<std::uint64_t> json_number(const Json& value);
std::optional<double> json_decimal(const Json& value);
unsigned dimension(const Json& value);
std::optional<double> iso_duration(std::string_view text);
std::string open_license(std::string_view reference);

}  // namespace drop
