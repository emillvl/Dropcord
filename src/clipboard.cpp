#include "clipboard.hpp"

#include <ole2.h>
#include <shellapi.h>
#include <shlobj.h>
#include <wincodec.h>
#include <wrl/client.h>

#include <algorithm>
#include <cstring>
#include <memory>

namespace drop {
namespace {

using Microsoft::WRL::ComPtr;

class ClipboardLock {
public:
    explicit ClipboardLock(HWND owner = nullptr) {
        for (unsigned attempt = 0; attempt < 10; ++attempt) {
            check_cancelled();
            if (OpenClipboard(owner)) {
                return;
            }
            wait_or_cancel(std::chrono::milliseconds(30 + attempt * 10));
        }
        throw Error(Exit::clipboard, "The Windows clipboard is busy. Close the application using it and retry.");
    }
    ~ClipboardLock() { CloseClipboard(); }
    ClipboardLock(const ClipboardLock&) = delete;
    ClipboardLock& operator=(const ClipboardLock&) = delete;
};

class GlobalBlock {
public:
    GlobalBlock() = default;
    explicit GlobalBlock(std::size_t bytes) : handle_(GlobalAlloc(GMEM_MOVEABLE | GMEM_ZEROINIT, bytes)) {
        if (!handle_) {
            throw Error(Exit::clipboard, "Could not allocate clipboard data.");
        }
    }
    ~GlobalBlock() {
        if (handle_) {
            GlobalFree(handle_);
        }
    }
    GlobalBlock(const GlobalBlock&) = delete;
    GlobalBlock& operator=(const GlobalBlock&) = delete;
    GlobalBlock(GlobalBlock&& other) noexcept : handle_(std::exchange(other.handle_, nullptr)) {}

    HGLOBAL get() const { return handle_; }
    void give_to_clipboard(UINT format) {
        if (!format || !SetClipboardData(format, handle_)) {
            throw Error(Exit::clipboard, "Windows could not set a clipboard format.");
        }
        handle_ = nullptr;
    }

private:
    HGLOBAL handle_ = nullptr;
};

class LockedMemory {
public:
    explicit LockedMemory(HGLOBAL handle) : handle_(handle), data_(GlobalLock(handle)) {
        if (!data_) {
            throw Error(Exit::clipboard, "Could not read or prepare clipboard memory.");
        }
    }
    ~LockedMemory() { GlobalUnlock(handle_); }
    LockedMemory(const LockedMemory&) = delete;
    LockedMemory& operator=(const LockedMemory&) = delete;
    void* data() const { return data_; }

private:
    HGLOBAL handle_;
    void* data_;
};

struct ComApartment {
    HRESULT result = CoInitializeEx(nullptr, COINIT_APARTMENTTHREADED | COINIT_DISABLE_OLE1DDE);
    ~ComApartment() {
        if (SUCCEEDED(result)) {
            CoUninitialize();
        }
    }
};

class Window {
public:
    Window() : handle_(CreateWindowExW(0, L"STATIC", L"Dropcord", 0, 0, 0, 0, 0,
                                       HWND_MESSAGE, nullptr, GetModuleHandleW(nullptr), nullptr)) {
        if (!handle_) {
            throw Error(Exit::clipboard, "Could not create a Windows clipboard owner.");
        }
    }
    ~Window() { DestroyWindow(handle_); }
    Window(const Window&) = delete;
    Window& operator=(const Window&) = delete;
    HWND get() const { return handle_; }

private:
    HWND handle_;
};

GlobalBlock file_data(std::span<const Delivered> files) {
    std::size_t characters = 1;
    for (const auto& file : files) {
        characters += file.path.native().size() + 1;
    }
    GlobalBlock block(sizeof(DROPFILES) + characters * sizeof(wchar_t));
    const LockedMemory memory(block.get());
    auto* header = static_cast<DROPFILES*>(memory.data());
    header->pFiles = sizeof(DROPFILES);
    header->fWide = TRUE;
    auto* path = reinterpret_cast<wchar_t*>(header + 1);
    for (const auto& file : files) {
        path = std::ranges::copy(file.path.native(), path).out + 1;
    }
    return block;
}

GlobalBlock dword_data(DWORD value) {
    GlobalBlock block(sizeof(DWORD));
    const LockedMemory memory(block.get());
    *static_cast<DWORD*>(memory.data()) = value;
    return block;
}

GlobalBlock snapshot_text() {
    const auto current = GetClipboardData(CF_UNICODETEXT);
    if (!current) {
        return {};
    }
    const auto size = GlobalSize(current);
    if (size == 0 || size > 65536) {
        return {};
    }
    GlobalBlock copy(size);
    const LockedMemory old_memory(current);
    const LockedMemory new_memory(copy.get());
    std::memcpy(new_memory.data(), old_memory.data(), size);
    return copy;
}

GlobalBlock image_data(const Delivered& file) {
    if (format_info(file.media.format).kind != Kind::image) {
        return {};
    }
    const ComApartment apartment;
    if (FAILED(apartment.result)) {
        return {};
    }
    ComPtr<IWICImagingFactory> factory;
    ComPtr<IWICBitmapDecoder> decoder;
    ComPtr<IWICBitmapFrameDecode> frame;
    ComPtr<IWICFormatConverter> converter;
    if (FAILED(CoCreateInstance(CLSID_WICImagingFactory, nullptr, CLSCTX_INPROC_SERVER,
                                IID_PPV_ARGS(factory.GetAddressOf()))) ||
        FAILED(factory->CreateDecoderFromFilename(system_path(file.path).c_str(), &GUID_VendorMicrosoft,
                                                   GENERIC_READ, WICDecodeMetadataCacheOnDemand,
                                                   decoder.GetAddressOf()))) {
        return {};
    }
    UINT count = 0;
    UINT width = 0;
    UINT height = 0;
    if (FAILED(decoder->GetFrameCount(&count)) || count != 1 ||
        FAILED(decoder->GetFrame(0, frame.GetAddressOf())) || FAILED(frame->GetSize(&width, &height)) ||
        width == 0 || height == 0 || static_cast<std::uint64_t>(width) * height > 32000000 ||
        FAILED(factory->CreateFormatConverter(converter.GetAddressOf())) ||
        FAILED(converter->Initialize(frame.Get(), GUID_WICPixelFormat32bppBGRA, WICBitmapDitherTypeNone,
                                     nullptr, 0, WICBitmapPaletteTypeCustom))) {
        return {};
    }
    const auto stride = 4 * width;
    const auto size = height * stride;
    GlobalBlock block(sizeof(BITMAPV5HEADER) + size);
    const LockedMemory memory(block.get());
    auto* dib = static_cast<BITMAPV5HEADER*>(memory.data());
    dib->bV5Size = sizeof(BITMAPV5HEADER);
    dib->bV5Width = static_cast<LONG>(width);
    dib->bV5Height = -static_cast<LONG>(height);
    dib->bV5Planes = 1;
    dib->bV5BitCount = 32;
    dib->bV5Compression = BI_BITFIELDS;
    dib->bV5SizeImage = size;
    dib->bV5RedMask = 0x00ff0000;
    dib->bV5GreenMask = 0x0000ff00;
    dib->bV5BlueMask = 0x000000ff;
    dib->bV5AlphaMask = 0xff000000;
    dib->bV5CSType = LCS_sRGB;
    dib->bV5Intent = LCS_GM_IMAGES;
    if (FAILED(converter->CopyPixels(nullptr, stride, size, reinterpret_cast<BYTE*>(dib + 1)))) {
        return {};
    }
    return block;
}

std::vector<fs::path> active_paths() {
    std::vector<fs::path> files;
    if (!IsClipboardFormatAvailable(CF_HDROP)) {
        return files;
    }
    const auto drop = static_cast<HDROP>(GetClipboardData(CF_HDROP));
    if (!drop) {
        throw Error(Exit::clipboard, "Could not check the active file clipboard.");
    }
    const auto total = DragQueryFileW(drop, UINT_MAX, nullptr, 0);
    if (total > 4096 || total == 0) {
        throw Error(Exit::clipboard, "Could not safely check the active file clipboard.");
    }
    files.reserve(total);
    for (UINT index = 0; index < total; ++index) {
        const auto length = DragQueryFileW(drop, index, nullptr, 0);
        std::wstring path(static_cast<std::size_t>(length) + 1, L'\0');
        if (length == 0 || DragQueryFileW(drop, index, path.data(), length + 1) != length) {
            throw Error(Exit::clipboard, "Could not check a path in the active file clipboard.");
        }
        path.resize(length);
        files.emplace_back(std::move(path));
    }
    return files;
}

}  // namespace

std::string clipboard_url() {
    const ClipboardLock clipboard;
    const auto handle = GetClipboardData(CF_UNICODETEXT);
    if (!handle) {
        throw Error(Exit::usage, "Supply a URL or copy an HTTP or HTTPS URL to the clipboard.");
    }
    const auto count = GlobalSize(handle) / sizeof(wchar_t);
    if (count == 0 || count > 65536) {
        throw Error(Exit::usage, "The clipboard does not contain a single HTTP or HTTPS URL.");
    }
    const LockedMemory memory(handle);
    const auto* text = static_cast<const wchar_t*>(memory.data());
    const auto* end = std::find(text, text + count, L'\0');
    if (end == text + count) {
        throw Error(Exit::usage, "The clipboard text is incomplete.");
    }
    return std::string(trim(utf8(std::wstring_view(text, end))));
}

std::size_t clean_clipboard_cache() {
    const ClipboardLock clipboard;
    const auto active = active_paths();
    return clean_batches(active);
}

void copy_media(std::span<const Delivered> files, ClipboardBatch& batch) {
    if (files.empty()) {
        throw Error(Exit::clipboard, "There are no media files to put on the clipboard.");
    }
    auto paths = file_data(files);
    auto effect = dword_data(DROPEFFECT_COPY);
    auto history = dword_data(0);
    auto sync = dword_data(0);
    auto bitmap = files.size() == 1 ? image_data(files.front()) : GlobalBlock{};
    const auto effect_format = RegisterClipboardFormatW(CFSTR_PREFERREDDROPEFFECT);
    const auto history_format = RegisterClipboardFormatW(L"CanIncludeInClipboardHistory");
    const auto sync_format = RegisterClipboardFormatW(L"CanUploadToCloudClipboard");
    if (!effect_format || !history_format || !sync_format) {
        throw Error(Exit::clipboard, "Windows could not prepare the file clipboard formats.");
    }
    const Window owner;
    const ClipboardLock clipboard(owner.get());
    auto old_text = snapshot_text();
    check_cancelled();
    if (!EmptyClipboard()) {
        throw Error(Exit::clipboard, "Windows could not replace the clipboard contents.");
    }
    try {
        paths.give_to_clipboard(CF_HDROP);
    } catch (...) {
        if (old_text.get()) {
            old_text.give_to_clipboard(CF_UNICODETEXT);
        }
        throw;
    }
    batch.keep();
    effect.give_to_clipboard(effect_format);
    history.give_to_clipboard(history_format);
    sync.give_to_clipboard(sync_format);
    if (bitmap.get()) {
        bitmap.give_to_clipboard(CF_DIBV5);
    }
}

}  // namespace drop
