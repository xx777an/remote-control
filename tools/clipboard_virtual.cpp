// S6.3 receive-side OLE adapter. No transport, local paths or temporary files.
// Call all exports on one dedicated STA, calling cv_pump() regularly even when
// idle. Call cv_clear() on session/offer invalidation and cv_done() before the
// thread exits. Keep the DLL loaded until all clients have released its COM
// objects (normally for the process lifetime).
//
// cv_publish copies names/sizes. The WINAPI callback runs synchronously on the
// STA: fill exactly length bytes (<= 256 KiB), or return FALSE. It must not
// reenter the adapter; the caller must bound its wait and keep it alive through
// cv_clear, successful replacement, or cv_done. Never recycle generations
// across sessions. There is no callback for publish, metadata, seek or EOF.
#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <windows.h>
#include <ole2.h>
#include <shlobj.h>

#include <algorithm>
#include <array>
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <limits>
#include <memory>
#include <new>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

namespace {
using ReadRange = BOOL (WINAPI *)(uint64_t, unsigned, uint64_t, unsigned, void*);
constexpr ULONG max_read = 262144;
constexpr unsigned max_files = 32;
constexpr unsigned max_name = 255;  // UTF-16 code units, excluding NUL.
constexpr uint64_t max_offset = std::numeric_limits<int64_t>::max();

enum FormatIndex { Owner, NoMonitor, Descriptor, Contents, DropEffect, FormatCount };
using Formats = std::array<FORMATETC, FormatCount>;

struct File {
    std::wstring name;
    uint64_t size;
};

struct Offer {
    uint64_t generation;
    ReadRange read;
    std::vector<File> files;
    // Non-owning. Revocation clears read before the adapter drops its object ref.
    IDataObject* identity = nullptr;

    bool is_current() const { return read && OleIsCurrentClipboard(identity) == S_OK; }
};

bool same_name(std::wstring_view a, std::wstring_view b) {
    return CompareStringOrdinal(a.data(), static_cast<int>(a.size()),
                                b.data(), static_cast<int>(b.size()), TRUE) == CSTR_EQUAL;
}

bool valid_name(std::wstring_view name) {
    if (name.empty() || name.size() > max_name || name.back() == L'.' || name.back() == L' ')
        return false;
    for (size_t i = 0; i < name.size(); ++i) {
        const wchar_t c = name[i];
        if (c < 32 || (c >= 127 && c <= 159) || std::wstring_view(L"<>:\"/\\|?*").find(c) != name.npos)
            return false;
        if (c >= 0xd800 && c <= 0xdbff) {
            if (++i == name.size() || name[i] < 0xdc00 || name[i] > 0xdfff)
                return false;
        } else if (c >= 0xdc00 && c <= 0xdfff) {
            return false;
        }
    }
    auto stem = name.substr(0, name.find(L'.'));
    while (!stem.empty() && stem.back() == L' ')
        stem.remove_suffix(1);
    for (auto device : {L"CON", L"PRN", L"AUX", L"NUL", L"CONIN$", L"CONOUT$"})
        if (same_name(stem, device))
            return false;
    return !(stem.size() == 4 && std::wstring_view(L"123456789\u00b9\u00b2\u00b3").find(stem[3]) != name.npos
            && (same_name(stem.substr(0, 3), L"COM") || same_name(stem.substr(0, 3), L"LPT")));
}

class Stream final : public IStream {
    ULONG refs_ = 1;
    std::shared_ptr<Offer> offer_;
    unsigned index_;
    uint64_t pos_;
    bool reading_ = false;

    const File& file() const { return offer_->files[index_]; }

public:
    Stream(std::shared_ptr<Offer> offer, unsigned index, uint64_t position = 0)
        : offer_(std::move(offer)), index_(index), pos_(position) {}

    HRESULT STDMETHODCALLTYPE QueryInterface(REFIID iid, void** out) override {
        if (!out) return E_POINTER;
        *out = nullptr;
        if (iid == IID_IUnknown || iid == IID_IStream) *out = static_cast<IStream*>(this);
        else if (iid == IID_ISequentialStream) *out = static_cast<ISequentialStream*>(this);
        else return E_NOINTERFACE;
        AddRef();
        return S_OK;
    }
    ULONG STDMETHODCALLTYPE AddRef() override { return ++refs_; }
    ULONG STDMETHODCALLTYPE Release() override {
        const auto refs = --refs_;
        if (!refs) delete this;
        return refs;
    }
    HRESULT STDMETHODCALLTYPE Read(void* out, ULONG count, ULONG* got) override {
        if (got) *got = 0;
        if (!out && count) return STG_E_INVALIDPOINTER;
        if (reading_) return E_UNEXPECTED;
        if (!offer_->is_current()) return STG_E_REVERTED;
        if (!count) return S_OK;
        if (pos_ >= file().size) return S_FALSE;
        reading_ = true;
        const ULONG wanted = static_cast<ULONG>(std::min<uint64_t>(count, file().size - pos_));
        ULONG total = 0;
        HRESULT hr = wanted == count ? S_OK : S_FALSE;
        while (total < wanted) {
            const ULONG chunk = std::min(max_read, wanted - total);
            const auto callback = offer_->read;
            if (!callback) { hr = STG_E_REVERTED; break; }
            if (!callback(offer_->generation, index_, pos_, chunk, static_cast<BYTE*>(out) + total)) {
                hr = STG_E_READFAULT;
                break;
            }
            if (!offer_->is_current()) { hr = STG_E_REVERTED; break; }
            pos_ += chunk;
            total += chunk;
        }
        reading_ = false;
        if (got) *got = total;
        return hr;
    }
    HRESULT STDMETHODCALLTYPE Write(const void*, ULONG, ULONG* put) override {
        if (put) *put = 0;
        return STG_E_ACCESSDENIED;
    }
    HRESULT STDMETHODCALLTYPE Seek(LARGE_INTEGER delta, DWORD origin, ULARGE_INTEGER* result) override {
        if (!offer_->read) return STG_E_REVERTED;
        if (reading_) return E_UNEXPECTED;
        uint64_t base;
        switch (origin) {
        case STREAM_SEEK_SET: base = 0; break;
        case STREAM_SEEK_CUR: base = pos_; break;
        case STREAM_SEEK_END: base = file().size; break;
        default: return STG_E_INVALIDFUNCTION;
        }
        if (delta.QuadPart < 0) {
            const uint64_t back = 0 - static_cast<uint64_t>(delta.QuadPart);
            if (back > base) return STG_E_INVALIDFUNCTION;
            pos_ = base - back;
        } else {
            const auto step = static_cast<uint64_t>(delta.QuadPart);
            if (step > max_offset - base) return STG_E_INVALIDFUNCTION;
            pos_ = base + step;
        }
        if (result) result->QuadPart = pos_;
        return S_OK;
    }
    HRESULT STDMETHODCALLTYPE SetSize(ULARGE_INTEGER) override { return STG_E_ACCESSDENIED; }
    HRESULT STDMETHODCALLTYPE CopyTo(IStream* target, ULARGE_INTEGER requested,
                                     ULARGE_INTEGER* read, ULARGE_INTEGER* written) override {
        if (read) read->QuadPart = 0;
        if (written) written->QuadPart = 0;
        if (!target) return STG_E_INVALIDPOINTER;
        if (!offer_->read) return STG_E_REVERTED;
        if (target == static_cast<IStream*>(this)) return STG_E_INVALIDFUNCTION;
        BYTE buffer[64 * 1024];
        uint64_t in = 0, out = 0;
        HRESULT result = S_OK;
        while (in < requested.QuadPart) {
            const auto count = static_cast<ULONG>(std::min<uint64_t>(sizeof buffer, requested.QuadPart - in));
            ULONG got = 0, put = 0;
            const HRESULT hr = Read(buffer, count, &got);
            in += got;
            if (got) {
                const HRESULT write_hr = target->Write(buffer, got, &put);
                out += put;
                if (FAILED(write_hr)) { result = write_hr; break; }
                if (put != got) { result = STG_E_MEDIUMFULL; break; }
            }
            if (hr != S_OK) { result = hr; break; }
        }
        if (read) read->QuadPart = in;
        if (written) written->QuadPart = out;
        return result;
    }
    HRESULT STDMETHODCALLTYPE Commit(DWORD) override { return STG_E_ACCESSDENIED; }
    HRESULT STDMETHODCALLTYPE Revert() override { return STG_E_ACCESSDENIED; }
    HRESULT STDMETHODCALLTYPE LockRegion(ULARGE_INTEGER, ULARGE_INTEGER, DWORD) override { return STG_E_INVALIDFUNCTION; }
    HRESULT STDMETHODCALLTYPE UnlockRegion(ULARGE_INTEGER, ULARGE_INTEGER, DWORD) override { return STG_E_INVALIDFUNCTION; }
    HRESULT STDMETHODCALLTYPE Stat(STATSTG* stat, DWORD flags) override {
        if (!stat) return STG_E_INVALIDPOINTER;
        *stat = {};
        if (flags != STATFLAG_DEFAULT && flags != STATFLAG_NONAME && flags != STATFLAG_NOOPEN)
            return STG_E_INVALIDFLAG;
        if (!offer_->read) return STG_E_REVERTED;
        if (flags != STATFLAG_NONAME) {
            const auto bytes = (file().name.size() + 1) * sizeof(wchar_t);
            stat->pwcsName = static_cast<wchar_t*>(CoTaskMemAlloc(bytes));
            if (!stat->pwcsName) return E_OUTOFMEMORY;
            std::memcpy(stat->pwcsName, file().name.c_str(), bytes);
        }
        stat->type = STGTY_STREAM;
        stat->grfMode = STGM_READ;
        stat->cbSize.QuadPart = file().size;
        return S_OK;
    }
    HRESULT STDMETHODCALLTYPE Clone(IStream** clone) override {
        if (!clone) return E_POINTER;
        *clone = nullptr;
        if (!offer_->read) return STG_E_REVERTED;
        *clone = new (std::nothrow) Stream(offer_, index_, pos_);
        return *clone ? S_OK : E_OUTOFMEMORY;
    }
};

class DataObject final : public IDataObject {
    ULONG refs_ = 1;
    Formats formats_;
    std::shared_ptr<Offer> offer_;

    HRESULT format_index(const FORMATETC& request, size_t& index) const {
        for (index = 0; index < formats_.size(); ++index) {
            const auto& available = formats_[index];
            if (request.cfFormat != available.cfFormat) continue;
            if (request.dwAspect != DVASPECT_CONTENT) return DV_E_DVASPECT;
            if (request.ptd) return DV_E_DVTARGETDEVICE;
            if (!(request.tymed & available.tymed)) return DV_E_TYMED;
            if (index == Contents) {
                if (request.lindex < 0 || static_cast<size_t>(request.lindex) >= offer_->files.size())
                    return DV_E_LINDEX;
            } else if (request.lindex != -1) {
                return DV_E_LINDEX;
            }
            return S_OK;
        }
        return DV_E_FORMATETC;
    }

public:
    DataObject(const Formats& formats, std::shared_ptr<Offer> offer)
        : formats_(formats), offer_(std::move(offer)) { offer_->identity = this; }
    void revoke() { offer_->read = nullptr; offer_->identity = nullptr; }

    HRESULT STDMETHODCALLTYPE QueryInterface(REFIID iid, void** out) override {
        if (!out) return E_POINTER;
        *out = nullptr;
        if (iid != IID_IUnknown && iid != IID_IDataObject) return E_NOINTERFACE;
        *out = static_cast<IDataObject*>(this);
        AddRef();
        return S_OK;
    }
    ULONG STDMETHODCALLTYPE AddRef() override { return ++refs_; }
    ULONG STDMETHODCALLTYPE Release() override {
        const auto refs = --refs_;
        if (!refs) delete this;
        return refs;
    }
    HRESULT STDMETHODCALLTYPE QueryGetData(FORMATETC* request) override {
        if (!request) return E_POINTER;
        size_t index;
        return format_index(*request, index);
    }
    HRESULT STDMETHODCALLTYPE GetData(FORMATETC* request, STGMEDIUM* medium) override {
        if (!medium) return E_POINTER;
        *medium = {};
        if (!request) return E_POINTER;
        size_t index;
        const HRESULT hr = format_index(*request, index);
        if (FAILED(hr)) return hr;
        if (!offer_->read) return STG_E_REVERTED;
        if (index == Contents) {
            auto stream = new (std::nothrow) Stream(offer_, static_cast<unsigned>(request->lindex));
            if (!stream) return E_OUTOFMEMORY;
            medium->tymed = TYMED_ISTREAM;
            medium->pstm = stream;
            return S_OK;
        }
        const auto count = offer_->files.size();
        const size_t bytes = index == Descriptor ? offsetof(FILEGROUPDESCRIPTORW, fgd) +
                                                     count * sizeof(FILEDESCRIPTORW) : sizeof(DWORD);
        HGLOBAL global = GlobalAlloc(GMEM_MOVEABLE | GMEM_ZEROINIT, bytes);
        if (!global) return E_OUTOFMEMORY;
        void* buffer = GlobalLock(global);
        if (!buffer) { GlobalFree(global); return E_OUTOFMEMORY; }
        if (index == Descriptor) {
            *static_cast<UINT*>(buffer) = static_cast<UINT>(count);
            auto descriptors = reinterpret_cast<FILEDESCRIPTORW*>(
                static_cast<BYTE*>(buffer) + offsetof(FILEGROUPDESCRIPTORW, fgd));
            for (size_t i = 0; i < count; ++i) {
                auto& desc = descriptors[i];
                const auto& file = offer_->files[i];
                desc.dwFlags = FD_FILESIZE | FD_ATTRIBUTES | FD_UNICODE;
                desc.dwFileAttributes = FILE_ATTRIBUTE_NORMAL;
                desc.nFileSizeHigh = static_cast<DWORD>(file.size >> 32);
                desc.nFileSizeLow = static_cast<DWORD>(file.size);
                std::copy(file.name.begin(), file.name.end(), desc.cFileName);
            }
        } else if (index == DropEffect) {
            *static_cast<DWORD*>(buffer) = DROPEFFECT_COPY;
        } else {
            std::memcpy(buffer, "RTC1", sizeof(DWORD));
        }
        GlobalUnlock(global);
        medium->tymed = TYMED_HGLOBAL;
        medium->hGlobal = global;
        return S_OK;
    }
    HRESULT STDMETHODCALLTYPE GetDataHere(FORMATETC*, STGMEDIUM*) override { return E_NOTIMPL; }
    HRESULT STDMETHODCALLTYPE GetCanonicalFormatEtc(FORMATETC*, FORMATETC* out) override {
        if (!out) return E_POINTER;
        out->ptd = nullptr;
        return DATA_S_SAMEFORMATETC;
    }
    HRESULT STDMETHODCALLTYPE SetData(FORMATETC*, STGMEDIUM*, BOOL) override { return E_NOTIMPL; }
    HRESULT STDMETHODCALLTYPE EnumFormatEtc(DWORD direction, IEnumFORMATETC** out) override {
        if (!out) return E_POINTER;
        *out = nullptr;
        if (direction != DATADIR_GET) return E_NOTIMPL;
        return SHCreateStdEnumFmtEtc(static_cast<UINT>(formats_.size()), formats_.data(), out);
    }
    HRESULT STDMETHODCALLTYPE DAdvise(FORMATETC*, DWORD, IAdviseSink*, DWORD*) override {
        return OLE_E_ADVISENOTSUPPORTED;
    }
    HRESULT STDMETHODCALLTYPE DUnadvise(DWORD) override { return OLE_E_ADVISENOTSUPPORTED; }
    HRESULT STDMETHODCALLTYPE EnumDAdvise(IEnumSTATDATA** out) override {
        if (out) *out = nullptr;
        return OLE_E_ADVISENOTSUPPORTED;
    }
};

thread_local bool initialized = false;
thread_local Formats formats{};
thread_local DataObject* current = nullptr;

void forget_current(bool clear) {
    if (!current) return;
    auto old = std::exchange(current, nullptr);
    old->revoke();  // Held IStreams cannot call a freed or unrelated session callback.
    if (clear && OleIsCurrentClipboard(old) == S_OK) OleSetClipboard(nullptr);
    old->Release();
}
} // namespace

#define CV_API extern "C" __declspec(dllexport)

CV_API HRESULT WINAPI cv_init() {
    if (initialized) return S_FALSE;
    const auto hr = OleInitialize(nullptr);
    if (FAILED(hr)) return hr;
    const wchar_t* names[FormatCount] = {L"Hermes.RemoteControl.ClipboardText.Owner.v1",
        L"ExcludeClipboardContentFromMonitorProcessing", L"FileGroupDescriptorW",
        L"FileContents", L"Preferred DropEffect"};
    for (size_t i = 0; i < formats.size(); ++i) {
        const UINT format = RegisterClipboardFormatW(names[i]);
        if (!format) {
            const auto error = GetLastError();
            OleUninitialize();
            return error ? HRESULT_FROM_WIN32(error) : E_FAIL;
        }
        formats[i] = {static_cast<CLIPFORMAT>(format), nullptr, DVASPECT_CONTENT,
                      i == Contents ? 0L : -1L, i == Contents ? TYMED_ISTREAM : TYMED_HGLOBAL};
    }
    initialized = true;
    return S_OK;
}

CV_API HRESULT WINAPI cv_publish(unsigned count, const wchar_t* const* names, const uint64_t* sizes,
                                 uint64_t generation, ReadRange read) {
    if (!initialized) return CO_E_NOTINITIALIZED;
    if (!count || count > max_files || !names || !sizes || !generation || !read) return E_INVALIDARG;
    try {
        auto offer = std::make_shared<Offer>();
        offer->generation = generation;
        offer->read = read;
        offer->files.reserve(count);
        for (unsigned i = 0; i < count; ++i) {
            if (!names[i] || sizes[i] > max_offset) return E_INVALIDARG;
            size_t length = 0;
            while (length <= max_name && names[i][length]) ++length;
            const std::wstring_view name(names[i], length);
            if (!valid_name(name)) return E_INVALIDARG;
            for (const auto& earlier : offer->files)
                if (same_name(earlier.name, name)) return E_INVALIDARG;
            offer->files.push_back({std::wstring(name), sizes[i]});
        }
        auto object = new DataObject(formats, std::move(offer));
        const HRESULT hr = OleSetClipboard(object);
        if (FAILED(hr)) { object->revoke(); object->Release(); return hr; }
        forget_current(false);
        current = object;
        return S_OK;
    } catch (const std::bad_alloc&) {
        return E_OUTOFMEMORY;
    }
}

CV_API void WINAPI cv_clear() {
    if (initialized) forget_current(true);
}

CV_API void WINAPI cv_pump() {
    if (!initialized) return;
    MSG msg;
    // Bound each pump and leave WM_QUIT for the host loop.
    for (unsigned i = 0; i < 64 && PeekMessageW(&msg, nullptr, 0, 0, PM_NOREMOVE); ++i) {
        if (msg.message == WM_QUIT) break;
        if (!PeekMessageW(&msg, nullptr, 0, 0, PM_REMOVE)) break;
        if (msg.message == WM_QUIT) { PostQuitMessage(static_cast<int>(msg.wParam)); break; }
        TranslateMessage(&msg);
        DispatchMessageW(&msg);
    }
    if (current && OleIsCurrentClipboard(current) == S_FALSE) forget_current(false);
}

CV_API void WINAPI cv_done() {
    if (!initialized) return;
    forget_current(true);
    initialized = false;
    OleUninitialize();
}
