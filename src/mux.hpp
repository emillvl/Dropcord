#pragma once

#include "storage.hpp"

namespace drop {

fs::path ffmpeg_path();
void mux_tracks(const fs::path& ffmpeg, const StageFile& video, const StageFile& audio, StageFile& output);

}  // namespace drop
