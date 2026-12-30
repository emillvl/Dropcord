#include "platforms.hpp"

#include "discovery.hpp"
#include "metadata.hpp"

#include <nlohmann/json.hpp>

#include <algorithm>
#include <array>

namespace drop {
namespace {

constexpr std::size_t api_limit = 2 * 1024 * 1024;

Json fetch_json(Http& http, const Scope& scope, const Url& endpoint) {
    auto [response, body] = read_text(http, scope, endpoint, api_limit, "application/json");
    if (endpoint.origin() != response.url.origin()) {
        throw Error(Exit::authorization, "The platform API redirected to an unexpected origin.");
    }
    auto result = parse_json(body);
    if (result.is_discarded()) {
        throw Error(Exit::unsupported, "The media platform returned invalid JSON metadata.");
    }
    return result;
}

bool safe_identifier(std::string_view id, std::size_t max = 128) {
    return !id.empty() && id.size() <= max && id != "." && id != ".." &&
        std::ranges::all_of(id, [](char c) {
            return (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') ||
                (c >= '0' && c <= '9') || c == '-' || c == '_' || c == '.';
        });
}

bool uuid(std::string_view id) {
    if (id.size() != 36) {
        return false;
    }
    for (std::size_t index = 0; index < id.size(); ++index) {
        if (index == 8 || index == 13 || index == 18 || index == 23) {
            if (id[index] != '-') return false;
        } else if (std::string_view("0123456789abcdefABCDEF").find(id[index]) == std::string_view::npos) {
            return false;
        }
    }
    return true;
}

std::string leaf(std::string_view path) {
    if (path.ends_with('/')) {
        path.remove_suffix(1);
    }
    return percent_decode(path.substr(path.rfind('/') + 1));
}

std::string text_value(const Json& data, std::string_view key) {
    return json_text(member(data, key));
}

std::string license_url(std::string reference) {
    return open_license(reference.starts_with("//") ? "https:" + reference : reference);
}

std::optional<Url> api_resource(const Url& page, const Scope& scope, std::string_view reference) {
    if (reference.empty()) {
        return {};
    }
    try {
        auto resource = page.resolve(reference);
        scope.allow(resource);
        if (page.scheme == "https" && resource.scheme != "https") {
            return {};
        }
        return resource;
    } catch (const Error&) {
        return {};
    }
}

std::optional<Resolution> commons(Http& http, const Scope& scope, const Url& page) {
    if (page.host != "commons.wikimedia.org") {
        return {};
    }
    std::string_view path = page.path;
    if (!path.starts_with("/wiki/")) {
        return {};
    }
    path.remove_prefix(6);
    auto title = percent_decode(path);
    const auto folded = lower(title);
    if (folded.starts_with("special:filepath/")) {
        title = "File:" + title.substr(17);
    } else if (!folded.starts_with("file:")) {
        return {};
    }
    std::ranges::replace(title, '_', ' ');
    if (title.size() <= 5 || title.size() > 512 || title.contains('|') || title.contains('\0')) {
        throw Error(Exit::usage, "Enter a Wikimedia Commons file page.");
    }
    const auto endpoint = Url::parse(
        "https://commons.wikimedia.org/w/api.php?action=query&format=json&formatversion=2&redirects=1"
        "&prop=imageinfo&iiprop=url%7Csize%7Cmime%7Cextmetadata&iilimit=1&titles=" + percent_encode(title));
    const auto json = fetch_json(http, scope, endpoint);
    const auto& pages = member(member(json, "query"), "pages");
    if (!pages.is_array() || pages.empty()) {
        throw Error(Exit::unsupported, "Commons did not return the file page.");
    }
    const auto& entry = pages.front();
    const auto& files = member(entry, "imageinfo");
    if (!files.is_array() || files.empty()) {
        throw Error(Exit::unsupported, "Commons did not return an original media file.");
    }
    const auto& file = files.front();
    const auto& metadata = member(file, "extmetadata");
    auto license = license_url(text_value(member(metadata, "LicenseUrl"), "value"));
    if (license.empty() && lower(text_value(member(metadata, "Copyrighted"), "value")) == "false") {
        const auto reported = text_value(member(metadata, "LicenseShortName"), "value");
        if (const auto name = lower(reported); name == "public domain" || name.starts_with("cc0")) {
            license = reported;
        }
    }
    if (license.empty()) {
        throw Error(Exit::authorization, "Commons did not report a supported open license for this file.");
    }
    const auto resource = api_resource(page, scope, text_value(file, "url"));
    if (!resource || resource->host != "upload.wikimedia.org") {
        throw Error(Exit::unsupported, "Commons did not provide a usable original file URL.");
    }
    auto candidate = make_candidate(*resource, lower(text_value(file, "mime")));
    if (candidate.format == Format::unknown) {
        throw Error(Exit::unsupported, "The original Commons file uses an unsupported media format.");
    }
    const auto artist = text_value(member(metadata, "Artist"), "value");
    candidate.credit = artist.empty() ? "" : html_text(artist);
    candidate.license = std::move(license);
    candidate.title = title.substr(5);
    candidate.filename = leaf(resource->path);
    candidate.size = json_number(member(file, "size"));
    candidate.width = dimension(member(file, "width"));
    candidate.height = dimension(member(file, "height"));
    candidate.authority = Authority::source_api;
    candidate.item = "1";
    return Resolution{"Wikimedia Commons", page, page, candidate.title,
                      title, {std::move(candidate)}};
}

std::optional<Resolution> openverse(Http& http, const Scope& scope, const Url& page) {
    if ((page.host != "openverse.org" && page.host != "www.openverse.org" &&
         page.host != "api.openverse.org") ||
        (!page.path.starts_with("/image/") && !page.path.starts_with("/v1/images/"))) {
        return {};
    }
    const auto id = leaf(page.path);
    if (!uuid(id)) {
        throw Error(Exit::usage, "Enter a single Openverse image page.");
    }
    const auto endpoint = Url::parse("https://api.openverse.org/v1/images/" + id + "/");
    const auto response = fetch_json(http, scope, endpoint);
    if (lower(text_value(response, "id")) != lower(id)) {
        throw Error(Exit::unsupported, "Openverse did not return the requested image.");
    }
    auto license = license_url(text_value(response, "license_url"));
    const auto resource = api_resource(page, scope, text_value(response, "url"));
    if (license.empty() || !resource) {
        throw Error(Exit::authorization, "Openverse did not provide an openly licensed image URL.");
    }
    auto candidate = make_candidate(*resource);
    if (candidate.format == Format::unknown) {
        candidate.format = format_hint({}, "." + lower(text_value(response, "filetype")));
    }
    candidate.kind = Kind::image;
    candidate.item = "1";
    candidate.authority = Authority::source_api;
    candidate.title = text_value(response, "title");
    candidate.size = json_number(member(response, "filesize"));
    candidate.width = dimension(member(response, "width"));
    candidate.height = dimension(member(response, "height"));
    candidate.license = std::move(license);
    candidate.credit = text_value(response, "creator");
    return Resolution{"Openverse", page, page, candidate.title, id, {std::move(candidate)}};
}

bool true_value(const Json& value) {
    const auto label = lower(json_text(value));
    return value == true || value == 1 || label == "true" || label == "1";
}

std::optional<Resolution> archive(Http& http, const Scope& scope, const Url& page) {
    if ((page.host != "archive.org" && page.host != "www.archive.org") ||
        !page.path.starts_with("/details/")) {
        return {};
    }
    const auto id = leaf(page.path);
    if (!safe_identifier(id)) {
        throw Error(Exit::usage, "Enter a single Internet Archive item page.");
    }
    const auto api = Url::parse("https://archive.org/metadata/" + id);
    const auto downloaded = fetch_json(http, scope, api);
    const auto& metadata = member(downloaded, "metadata");
    const auto& declarations = member(metadata, "licenseurl");
    auto license = license_url(json_text(declarations));
    if (declarations.is_array() && declarations.size() == 1) {
        license = license_url(json_text(declarations.front()));
    }
    if (license.empty() || true_value(member(metadata, "access-restricted-item")) ||
        true_value(member(metadata, "no-download")) || true_value(member(metadata, "nodownload"))) {
        throw Error(Exit::authorization, "The Archive item is restricted or has no supported open license.");
    }
    Resolution result{"Internet Archive", page, page, text_value(metadata, "title"), id, {}};
    const auto& files = member(downloaded, "files");
    if (files.is_array()) {
        for (const auto& entry : files) {
            const auto name = text_value(entry, "name");
            if (name.empty() || name.size() > 1024 || name.find_first_of("/\\\0", 0, 3) != std::string::npos ||
                name.starts_with("__ia_thumb") || text_value(entry, "source") != "original" ||
                true_value(member(entry, "private")) || format_hint({}, name) == Format::unknown) {
                continue;
            }
            auto candidate = make_candidate(Url::parse("https://archive.org/download/" + id + "/" + percent_encode(name)));
            candidate.item = std::to_string(result.candidates.size() + 1);
            candidate.authority = Authority::source_api;
            candidate.filename = name;
            candidate.size = json_number(member(entry, "size"));
            candidate.width = dimension(member(entry, "width"));
            candidate.height = dimension(member(entry, "height"));
            candidate.license = license;
            candidate.credit = text_value(metadata, "creator");
            result.candidates.push_back(std::move(candidate));
            if (result.candidates.size() >= 160) break;
        }
    }
    if (result.candidates.empty()) {
        throw Error(Exit::unsupported, "The Archive item has no supported original media files.");
    }
    return result;
}

std::optional<Resolution> peertube(Http& http, const Scope& scope, const Url& page) {
    if (!page.path.starts_with("/w/") && !page.path.starts_with("/videos/watch/")) {
        return {};
    }
    const auto id = leaf(page.path);
    if (!uuid(id) && !(id.size() == 22 && safe_identifier(id, 22))) {
        return {};
    }
    Json video;
    try {
        video = fetch_json(http, scope, page.resolve("/api/v1/videos/" + id));
    } catch (const Error& error) {
        if (error.code == Exit::unsupported) {
            return {};
        }
        throw;
    }
    const auto confirmed = text_value(video, "uuid");
    if (!uuid(confirmed) || (confirmed != id && text_value(video, "shortUUID") != id)) {
        return {};
    }
    const auto privacy = json_number(member(member(video, "privacy"), "id"));
    if (member(video, "downloadEnabled") != true || !privacy || (*privacy != 1 && *privacy != 2)) {
        throw Error(Exit::authorization, "The video's owner or instance has disabled public downloads.");
    }
    if (member(video, "isLive") == true) {
        throw Error(Exit::unsupported, "Live PeerTube streams do not provide a finite download.");
    }
    Resolution result{"PeerTube", page, page, text_value(video, "name"), confirmed, {}};
    const auto& files = member(video, "files");
    if (files.is_array()) {
        for (const auto& file : files) {
            const auto resource = api_resource(page, scope, text_value(file, "fileDownloadUrl"));
            if (!resource) {
                continue;
            }
            auto candidate = make_candidate(*resource);
            candidate.authority = Authority::source_api;
            candidate.item = "1";
            candidate.title = result.title;
            candidate.kind = Kind::video;
            candidate.duration = json_decimal(member(video, "duration"));
            candidate.frame_rate = json_decimal(member(file, "fps"));
            candidate.size = json_number(member(file, "size"));
            candidate.width = dimension(member(file, "width"));
            candidate.height = dimension(member(file, "height"));
            if (!candidate.height) {
                candidate.height = dimension(member(member(file, "resolution"), "id"));
            }
            candidate.license = text_value(member(video, "licence"), "label");
            candidate.credit = text_value(member(video, "account"), "displayName");
            result.candidates.push_back(std::move(candidate));
        }
    }
    if (result.candidates.empty()) {
        throw Error(Exit::unsupported, "PeerTube did not offer a progressive file download.");
    }
    return result;
}

}  // namespace

std::optional<Resolution> resolve_platform(Http& http, const Scope& scope, const Url& url) {
    constexpr std::array resolvers{commons, openverse, archive, peertube};
    for (const auto resolver : resolvers) {
        if (auto result = resolver(http, scope, url)) {
            return result;
        }
    }
    return {};
}

}  // namespace drop
