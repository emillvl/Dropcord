#pragma once

#include "download.hpp"

namespace drop {

std::string clipboard_url();
std::size_t clean_clipboard_cache();
void copy_media(std::span<const Delivered> files, ClipboardBatch& batch);

}  // namespace drop
