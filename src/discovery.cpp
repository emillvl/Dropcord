#include "discovery.hpp"

#include "metadata.hpp"

#include <lexbor/html/html.h>
#include <nlohmann/json.hpp>

#include <algorithm>
#include <array>
#include <map>
#include <set>

namespace drop {
namespace {

using Node = lxb_dom_node_t;
using Document = std::unique_ptr<lxb_html_document_t, decltype(&lxb_html_document_destroy)>;

Document parse_html(std::string_view input) {
    Document document(lxb_html_document_create(), lxb_html_document_destroy);
    if (!document || lxb_html_document_parse(document.get(),
            reinterpret_cast<const lxb_char_t*>(input.data()), input.size()) != LXB_STATUS_OK) {
        throw Error(Exit::unsupported, "Could not parse the webpage.");
    }
    return document;
}

std::string_view attr(Node* node, std::string_view key) {
    std::size_t length = 0;
    const auto* value = lxb_dom_element_get_attribute(lxb_dom_interface_element(node),
        reinterpret_cast<const lxb_char_t*>(key.data()), key.size(), &length);
    return value ? std::string_view(reinterpret_cast<const char*>(value), length) : std::string_view{};
}

bool has_attr(Node* node, std::string_view key) {
    return lxb_dom_element_has_attribute(lxb_dom_interface_element(node),
        reinterpret_cast<const lxb_char_t*>(key.data()), key.size());
}

std::string_view text(Node* node) {
    std::size_t length = 0;
    const auto* value = lxb_dom_node_text_content(node, &length);
    return value ? std::string_view(reinterpret_cast<const char*>(value), length) : std::string_view{};
}

std::vector<Node*> elements(lxb_html_document_t* document) {
    std::vector<Node*> selected;
    std::size_t nodes = 0;
    unsigned depth = 0;
    const auto* root = lxb_dom_interface_node(document);
    auto* node = root->first_child;
    while (node) {
        if (++nodes > 50000 || depth > 128) {
            throw Error(Exit::unsupported, "The webpage exceeds the discovery complexity limit.");
        }
        if (node->type == LXB_DOM_NODE_TYPE_ELEMENT) {
            selected.push_back(node);
        }
        if (node->first_child) {
            node = node->first_child;
            ++depth;
        } else {
            while (node->parent != root && !node->next) {
                node = node->parent;
                --depth;
            }
            node = node->next;
        }
    }
    return selected;
}

bool token(std::string_view values, std::string_view wanted, std::string_view separators = " \t\r\n") {
    while (!values.empty()) {
        const auto end = values.find_first_of(separators);
        if (values.substr(0, end) == wanted) {
            return true;
        }
        if (end == std::string_view::npos) {
            return false;
        }
        values.remove_prefix(end + 1);
    }
    return false;
}

bool no_download(Node* node) {
    const auto value = lower(attr(node, "data-downloadable"));
    return token(lower(attr(node, "controlslist")), "nodownload") || value == "false" || value == "0";
}

bool incidental(Node* node) {
    switch (node->local_name) {
    case LXB_TAG_NAV: case LXB_TAG_HEADER: case LXB_TAG_FOOTER: case LXB_TAG_ASIDE:
    case LXB_TAG_FORM: case LXB_TAG_BUTTON: case LXB_TAG_TEMPLATE:
        return true;
    default:
        break;
    }
    if (has_attr(node, "hidden") || lower(attr(node, "aria-hidden")) == "true") {
        return true;
    }
    const auto role = lower(attr(node, "role"));
    if (role == "navigation" || role == "banner" || role == "presentation" || role == "complementary") {
        return true;
    }
    const auto markers = lower(attr(node, "class")) + ' ' + lower(attr(node, "id"));
    constexpr std::string_view noise[]{
        "ad", "ads", "advert", "advertisement", "avatar", "badge", "beacon", "logo",
        "icon", "pixel", "sidebar", "sprite", "tracking"
    };
    return std::ranges::any_of(noise, [&](auto word) { return token(markers, word, " \t\r\n_-"); });
}

struct Context {
    Node* group;
    bool primary = false;
    bool incidental = false;
    bool blocked = false;
};

Context context(Node* node) {
    Context result{node};
    bool grouped = false;
    for (auto* parent = node; parent && parent->type == LXB_DOM_NODE_TYPE_ELEMENT; parent = parent->parent) {
        const auto tag = parent->local_name;
        if (!grouped && (tag == LXB_TAG_VIDEO || tag == LXB_TAG_AUDIO || tag == LXB_TAG_PICTURE ||
                         (tag == LXB_TAG_A && has_attr(parent, "download")))) {
            result.group = parent;
            grouped = true;
        }
        result.primary = result.primary || tag == LXB_TAG_MAIN || tag == LXB_TAG_ARTICLE ||
                         tag == LXB_TAG_FIGURE || tag == LXB_TAG_VIDEO || tag == LXB_TAG_AUDIO;
        result.incidental = result.incidental || incidental(parent);
        result.blocked = result.blocked || no_download(parent);
    }
    return result;
}

unsigned html_dimension(std::string_view value) {
    const auto parsed = number(value);
    return parsed && *parsed <= 1000000 ? static_cast<unsigned>(*parsed) : 0;
}

std::string schema_type(const Json& object) {
    const auto& value = member(object, "@type");
    if (value.is_array()) {
        for (const auto& type : value) {
            auto name = lower(json_text(type));
            if (name.ends_with("imageobject") || name.ends_with("videoobject") ||
                name.ends_with("audioobject") || name.ends_with("mediaobject")) {
                return name.substr(name.find_last_of(":/#") + 1);
            }
        }
        return {};
    }
    auto name = lower(json_text(value));
    return name.substr(name.find_last_of(":/#") + 1);
}

struct Attributes {
    Kind kind = Kind::unknown;
    unsigned width = 0;
    unsigned height = 0;
    int relevance = 0;
    Authority authority = Authority::none;
    std::string mime;
    std::string title;
    std::string filename;
    std::string license;
    std::string credit;
};

class Discovery {
public:
    Discovery(Url page, const Scope& scope, bool use_page_license)
        : base_(std::move(page)), scope_(scope), use_page_license_(use_page_license) {}

    Discovered run(const std::vector<Node*>& nodes);

private:
    std::optional<Url> url(std::string_view reference) const {
        if (reference.empty() || reference.starts_with('#')) {
            return {};
        }
        try {
            auto resolved = base_.resolve(reference);
            scope_.allow(resolved);
            if (base_.scheme == "https" && resolved.scheme != "https") {
                return {};
            }
            return resolved;
        } catch (const Error&) {
            return {};
        }
    }

    std::string group(Node* node) {
        return groups_.try_emplace(node, std::to_string(groups_.size() + 1)).first->second;
    }

    void add(std::string_view reference, const std::string& group, const Attributes& attrs, bool blocked);
    void srcset(std::string_view sources, const std::string& id, const Attributes& attrs, bool blocked);
    void dom(Node* node);
    void graph(const Json& value);
    void og(const std::vector<Node*>& nodes);

    Url base_;
    const Scope& scope_;
    bool use_page_license_;
    Discovered result_;
    std::string license_;
    std::string author_;
    bool globally_blocked_ = false;
    std::map<Node*, std::string> groups_;
    std::map<std::string, std::size_t> seen_;
    std::set<std::string> blocked_;
    unsigned schema_budget_ = 4096;
};

void Discovery::add(std::string_view reference, const std::string& id, const Attributes& attrs, bool blocked) {
    if (result_.candidates.size() >= 160 && !blocked) {
        return;
    }
    auto target = url(trim(reference));
    if (!target) {
        return;
    }
    if (blocked) {
        blocked_.insert(target->text);
        result_.has_restrictions = true;
        return;
    }
    auto candidate = make_candidate(std::move(*target), attrs.mime);
    if (candidate.kind == Kind::unknown) {
        candidate.kind = attrs.kind;
    }
    if (candidate.protocol == Protocol::file && candidate.kind == Kind::unknown &&
        attrs.authority != Authority::download_link) {
        return;
    }
    if ((attrs.width && attrs.width < 8) || (attrs.height && attrs.height < 8) ||
        (attrs.kind == Kind::image && attrs.width && attrs.height && attrs.width <= 32 && attrs.height <= 32)) {
        return;
    }
    candidate.item = id;
    candidate.width = attrs.width;
    candidate.height = attrs.height;
    candidate.title = attrs.title;
    candidate.filename = attrs.filename;
    candidate.relevance = attrs.relevance;
    candidate.license = attrs.license.empty() ? license_ : attrs.license;
    candidate.credit = attrs.credit.empty() ? author_ : attrs.credit;
    candidate.authority = attrs.authority == Authority::none && !candidate.license.empty()
        ? Authority::open_license : attrs.authority;

    const auto [position, inserted] = seen_.try_emplace(candidate.url.text, result_.candidates.size());
    if (inserted) {
        result_.candidates.push_back(std::move(candidate));
    } else {
        auto& existing = result_.candidates[position->second];
        existing.width = existing.width ? existing.width : candidate.width;
        existing.height = existing.height ? existing.height : candidate.height;
        existing.relevance = std::max(existing.relevance, candidate.relevance);
        existing.authority = std::max(existing.authority, candidate.authority);
        if (existing.license.empty()) existing.license = candidate.license;
        if (existing.credit.empty()) existing.credit = candidate.credit;
        if (existing.filename.empty()) existing.filename = candidate.filename;
        if (existing.title.empty()) existing.title = candidate.title;
    }
}

void Discovery::srcset(std::string_view sources, const std::string& id, const Attributes& attrs, bool blocked) {
    auto variant = attrs;
    for (unsigned count = 0; count < 24 && !trim(sources).empty(); ++count) {
        sources = trim(sources);
        if (sources.starts_with(',')) {
            sources.remove_prefix(1);
            continue;
        }
        const auto whitespace = sources.find_first_of(" \t\r\n");
        auto reference = sources.substr(0, whitespace);
        variant.width = attrs.width;
        variant.height = attrs.height;
        if (reference.ends_with(',')) {
            reference.remove_suffix(1);
            add(reference, id, variant, blocked);
            sources = whitespace != std::string_view::npos ? sources.substr(whitespace) : std::string_view{};
            continue;
        }
        if (whitespace == std::string_view::npos) {
            add(reference, id, variant, blocked);
            break;
        }
        sources = trim(sources.substr(whitespace));
        const auto comma = sources.find(',');
        const auto descriptor = trim(sources.substr(0, comma));
        if (descriptor.ends_with('w')) {
            variant.width = html_dimension(descriptor.substr(0, descriptor.size() - 1));
            if (attrs.width && attrs.height && variant.width) {
                variant.height = static_cast<unsigned>(
                    static_cast<std::uint64_t>(variant.width) * attrs.height / attrs.width);
            } else {
                variant.height = 0;
            }
        } else if (descriptor.ends_with('x') && attrs.width && attrs.height) {
            const auto scale = html_dimension(descriptor.substr(0, descriptor.size() - 1));
            if (scale > 0 && scale <= 8) {
                variant.width *= scale;
                variant.height *= scale;
            }
        }
        add(reference, id, variant, blocked);
        sources = comma == std::string_view::npos ? std::string_view{} : sources.substr(comma + 1);
    }
}

void Discovery::dom(Node* node) {
    const auto tag = node->local_name;
    if (tag != LXB_TAG_A && tag != LXB_TAG_LINK && tag != LXB_TAG_IMG && tag != LXB_TAG_SOURCE &&
        tag != LXB_TAG_VIDEO && tag != LXB_TAG_AUDIO && tag != LXB_TAG_EMBED && tag != LXB_TAG_OBJECT) {
        return;
    }
    const auto rel = lower(attr(node, "rel"));
    const auto explicit_link = (tag == LXB_TAG_A && has_attr(node, "download")) ||
        ((tag == LXB_TAG_A || tag == LXB_TAG_LINK) && token(rel, "enclosure"));
    if ((tag == LXB_TAG_A || tag == LXB_TAG_LINK) && !explicit_link) {
        return;
    }
    const auto place = context(node);
    if (place.incidental && !place.blocked) {
        return;
    }
    Attributes attrs;
    attrs.relevance = explicit_link ? 100 : place.primary ? 84 : 44;
    attrs.authority = explicit_link ? Authority::download_link : Authority::none;
    attrs.mime = lower(trim(attr(node, "type")));
    attrs.width = html_dimension(attr(node, "width"));
    attrs.height = html_dimension(attr(node, "height"));
    attrs.title = attr(node, "alt");
    const auto blocked = globally_blocked_ || place.blocked;
    auto* grouping = place.group;
    if (tag == LXB_TAG_SOURCE && grouping == node) {
        return;
    }
    if (tag == LXB_TAG_IMG || grouping->local_name == LXB_TAG_PICTURE) {
        attrs.kind = Kind::image;
    } else if (grouping->local_name == LXB_TAG_VIDEO) {
        attrs.kind = Kind::video;
    } else if (grouping->local_name == LXB_TAG_AUDIO) {
        attrs.kind = Kind::audio;
    }

    if (explicit_link) {
        attrs.filename = attr(node, "download");
        const auto link = attr(node, "href");
        const auto typed = format_hint(attrs.mime, link) != Format::unknown ||
            protocol_hint(attrs.mime, link) != Protocol::file;
        if (typed || !attrs.filename.empty() || has_attr(node, "download")) {
            add(link, group(grouping), attrs, blocked);
        }
        return;
    }
    const auto reference = tag == LXB_TAG_OBJECT ? attr(node, "data") : attr(node, "src");
    add(reference, group(grouping), attrs, blocked);
    if (tag == LXB_TAG_IMG || tag == LXB_TAG_SOURCE) {
        srcset(attr(node, "srcset"), group(grouping), attrs, blocked);
    }
}

void Discovery::graph(const Json& value) {
    if (schema_budget_ == 0) {
        return;
    }
    --schema_budget_;
    if (value.is_array()) {
        for (const auto& item : value) {
            graph(item);
        }
        return;
    }
    if (!value.is_object()) {
        return;
    }

    const auto type = schema_type(value);
    if (type == "imageobject" || type == "videoobject" || type == "audioobject" || type == "mediaobject") {
        Attributes attrs;
        attrs.kind = type == "imageobject" ? Kind::image : type == "videoobject" ? Kind::video
                    : type == "audioobject" ? Kind::audio : Kind::unknown;
        attrs.relevance = 88;
        attrs.mime = lower(json_text(member(value, "encodingFormat")));
        attrs.width = dimension(member(value, "width"));
        attrs.height = dimension(member(value, "height"));
        attrs.title = json_text(member(value, "name"));
        const auto& license = member(value, "license");
        attrs.license = open_license(license.is_object() ? json_text(member(license, "url")) : json_text(license));
        const auto& creator = member(value, "creator");
        attrs.credit = creator.is_object() ? json_text(member(creator, "name")) : json_text(creator);
        auto reference = json_text(member(value, "contentUrl"));
        if (reference.empty()) {
            const auto fallback = json_text(member(value, "url"));
            if (format_hint(attrs.mime, fallback) != Format::unknown) {
                reference = fallback;
            }
        }
        const auto blocked = globally_blocked_ || member(value, "isAccessibleForFree") == false ||
            member(value, "isDownloadable") == false;
        const auto id = "schema-" + std::to_string(schema_budget_);
        add(reference, id, attrs, blocked);
        const auto& encodings = member(value, "encoding");
        if (encodings.is_array()) {
            for (const auto& encoding : encodings) {
                auto variant = attrs;
                variant.mime = lower(json_text(member(encoding, "encodingFormat")));
                variant.width = dimension(member(encoding, "width"));
                variant.height = dimension(member(encoding, "height"));
                add(json_text(member(encoding, "contentUrl")), id, variant,
                    blocked || member(encoding, "isAccessibleForFree") == false ||
                    member(encoding, "isDownloadable") == false);
            }
        }
    }
    constexpr std::string_view children[]{
        "@graph", "mainEntity", "itemListElement", "item", "associatedMedia", "image",
        "video", "audio", "hasPart"
    };
    for (const auto child : children) {
        if (const auto& property = member(value, child); !property.is_null()) {
            graph(property);
        }
    }
}

void Discovery::og(const std::vector<Node*>& nodes) {
    struct Entry {
        std::string reference;
        std::string secure;
        Attributes attrs;
    };
    std::array<std::vector<Entry>, 3> media;
    const std::array<std::string_view, 3> names{"og:image", "og:video", "og:audio"};
    const std::array<Kind, 3> kinds{Kind::image, Kind::video, Kind::audio};
    for (auto* node : nodes) {
        if (node->local_name != LXB_TAG_META) {
            continue;
        }
        const auto property = lower(attr(node, "property"));
        for (std::size_t index = 0; index < names.size(); ++index) {
            if (!property.starts_with(names[index])) {
                continue;
            }
            auto& entries = media[index];
            const auto suffix = std::string_view(property).substr(names[index].size());
            const auto content = attr(node, "content");
            if (suffix.empty() || suffix == ":url" || entries.empty()) {
                if ((suffix.empty() || suffix == ":url") && entries.size() < 32) {
                    Attributes attrs;
                    attrs.kind = kinds[index];
                    attrs.relevance = 82;
                    entries.push_back({std::string(content), {}, std::move(attrs)});
                }
                continue;
            }
            auto& current = entries.back();
            if (suffix == ":secure_url") current.secure = content;
            if (suffix == ":type") current.attrs.mime = lower(content);
            if (suffix == ":width") current.attrs.width = html_dimension(content);
            if (suffix == ":height") current.attrs.height = html_dimension(content);
            if (suffix == ":alt") current.attrs.title = content;
        }
    }
    std::size_t item = 0;
    for (std::size_t index = 0; index < media.size(); ++index) {
        if (index == 0 && !media[1].empty()) {
            continue;
        }
        for (const auto& entry : media[index]) {
            const auto id = "og-" + std::to_string(++item);
            const auto resolved = url(entry.reference);
            if (resolved) {
                if (const auto prior = seen_.find(resolved->text); prior != seen_.end()) {
                    const auto group_id = result_.candidates[prior->second].item;
                    add(entry.reference, group_id, entry.attrs, globally_blocked_);
                    add(entry.secure, group_id, entry.attrs, globally_blocked_);
                    continue;
                }
            }
            add(entry.reference, id, entry.attrs, globally_blocked_);
            add(entry.secure, id, entry.attrs, globally_blocked_);
        }
    }
}

Discovered Discovery::run(const std::vector<Node*>& nodes) {
    bool has_base = false;
    for (auto* node : nodes) {
        const auto tag = node->local_name;
        if (tag == LXB_TAG_BASE && !has_base) {
            if (const auto location = url(attr(node, "href"))) {
                base_ = *location;
                has_base = true;
            }
        } else if (tag == LXB_TAG_TITLE && result_.title.empty()) {
            result_.title = display_text(text(node));
        } else if (tag == LXB_TAG_LINK && use_page_license_ && token(lower(attr(node, "rel")), "license")) {
            const auto href = url(attr(node, "href"));
            const auto allowed = href ? open_license(href->text) : std::string{};
            if (!allowed.empty()) license_ = allowed;
        } else if (tag == LXB_TAG_META) {
            const auto name = lower(attr(node, "name"));
            const auto content = attr(node, "content");
            if (name == "download" && (lower(content) == "none" || lower(content) == "false")) {
                globally_blocked_ = true;
            } else if (name == "author") {
                author_ = content;
            }
        }
    }
    for (auto* node : nodes) {
        dom(node);
        if (node->local_name == LXB_TAG_SCRIPT && lower(attr(node, "type")) == "application/ld+json") {
            graph(parse_json(text(node)));
        }
    }
    og(nodes);
    auto& candidates = result_.candidates;
    std::erase_if(candidates, [&](const auto& candidate) { return blocked_.contains(candidate.url.text); });
    std::map<std::string, std::pair<unsigned, unsigned>> geometry;
    for (const auto& candidate : candidates) {
        if (candidate.width && candidate.height) {
            geometry.try_emplace(candidate.item, candidate.width, candidate.height);
        }
    }
    for (auto& candidate : candidates) {
        if (candidate.width && !candidate.height) {
            if (const auto ratio = geometry.find(candidate.item); ratio != geometry.end()) {
                const auto [width, height] = ratio->second;
                candidate.height = static_cast<unsigned>(static_cast<std::uint64_t>(candidate.width) *
                                                         height / width);
            }
        }
    }
    return std::move(result_);
}

}  // namespace

Discovered discover_html(const Url& page, const Scope& scope, std::string_view html,
                         bool use_page_license) {
    const auto document = parse_html(html);
    return Discovery(page, scope, use_page_license).run(elements(document.get()));
}

std::string html_text(std::string_view html) {
    const auto document = parse_html(html);
    const auto* body = lxb_html_document_body_element(document.get());
    return body ? display_text(text(const_cast<Node*>(lxb_dom_interface_node(body)))) : std::string{};
}

}  // namespace drop
