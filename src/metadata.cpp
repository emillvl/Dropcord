#include "metadata.hpp"

#include <nlohmann/json.hpp>

#include <algorithm>
#include <charconv>
#include <cmath>

namespace drop {

Json parse_json(std::string_view text) {
    try {
        return Json::parse(text.begin(), text.end(), [](int depth, Json::parse_event_t, Json&) {
            if (depth > 48) {
                throw Error(Exit::unsupported, "JSON metadata exceeds its nesting limit.");
            }
            return true;
        }, false);
    } catch (const Error&) {
        return Json(Json::value_t::discarded);
    }
}

const Json& member(const Json& object, std::string_view key) {
    static const Json missing;
    if (object.is_object()) {
        const auto entry = object.find(key);
        if (entry != object.end()) {
            return *entry;
        }
    }
    return missing;
}

std::string json_text(const Json& value) {
    return value.is_string() ? value.get<std::string>() : std::string{};
}

std::optional<std::uint64_t> json_number(const Json& value) {
    if (value.is_number_unsigned()) {
        return value.get<std::uint64_t>();
    }
    if (value.is_number_integer()) {
        const auto integer = value.get<std::int64_t>();
        if (integer >= 0) {
            return static_cast<std::uint64_t>(integer);
        }
    } else if (value.is_string()) {
        return number(value.get_ref<const std::string&>());
    }
    return {};
}

std::optional<double> json_decimal(const Json& value) {
    if (!value.is_number()) {
        return {};
    }
    const auto decimal = value.get<double>();
    return std::isfinite(decimal) && decimal >= 0 ? std::optional(decimal) : std::nullopt;
}

unsigned dimension(const Json& value) {
    const auto found = json_number(value.is_object() ? member(value, "value") : value);
    return found && *found <= 1000000 ? static_cast<unsigned>(*found) : 0;
}

std::optional<double> iso_duration(std::string_view text) {
    if (!text.starts_with("PT")) {
        return {};
    }
    text.remove_prefix(2);
    double total = 0;
    auto previous = 3601.0;
    bool known = false;
    while (!text.empty()) {
        const auto unit = text.find_first_of("HMS");
        if (unit == std::string_view::npos) {
            return {};
        }
        const auto factor = text[unit] == 'H' ? 3600.0 : text[unit] == 'M' ? 60.0 : 1.0;
        double part = 0;
        const auto [end, error] = std::from_chars(text.data(), text.data() + unit, part);
        if (error != std::errc{} || end != text.data() + unit || !std::isfinite(part) ||
            part < 0 || factor >= previous) {
            return {};
        }
        total += part * factor;
        previous = factor;
        known = true;
        text.remove_prefix(unit + 1);
    }
    return known && std::isfinite(total) ? std::optional(total) : std::nullopt;
}

std::string open_license(std::string_view reference) {
    if (reference.empty()) {
        return {};
    }
    try {
        const auto url = Url::parse(reference);
        if (!host_is(url.host, "creativecommons.org")) {
            return {};
        }
        const auto path = lower(url.path);
        if (path.starts_with("/publicdomain/zero/1.0/") || path == "/publicdomain/zero/1.0") {
            return "CC0 1.0";
        }
        if (path.starts_with("/publicdomain/mark/1.0/") || path == "/publicdomain/mark/1.0") {
            return "Public Domain Mark 1.0";
        }
        constexpr std::string_view licenses[]{"by", "by-sa", "by-nd", "by-nc", "by-nc-sa", "by-nc-nd"};
        for (const auto license : licenses) {
            const auto prefix = "/licenses/" + std::string(license) + "/";
            if (path.starts_with(prefix)) {
                auto suffix = std::string_view(path).substr(prefix.size());
                const auto version = suffix.substr(0, suffix.find('/'));
                if (version == "1.0" || version == "2.0" || version == "2.5" ||
                    version == "3.0" || version == "4.0") {
                    auto name = "CC " + std::string(license) + " " + std::string(version);
                    std::ranges::transform(name, name.begin(), [](char c) {
                        return c >= 'a' && c <= 'z' ? static_cast<char>(c - ('a' - 'A')) : c;
                    });
                    return name;
                }
            }
        }
    } catch (const Error&) {
    }
    return {};
}

}  // namespace drop
