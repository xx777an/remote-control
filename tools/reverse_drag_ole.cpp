#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include "reverse_drag_ole.h"
#include <ole2.h>
#include <shlobj.h>

#include <algorithm>
#include <cstddef>
#include <limits>
#include <memory>
#include <new>
#include <string>
#include <string_view>
#include <vector>

namespace reverse_drag_ole {
namespace {
constexpr unsigned max_files = 32;
constexpr size_t max_name = 255;
constexpr ULONG max_read = 262144;
constexpr uint64_t max_offset = std::numeric_limits<int64_t>::max();

bool same_name(std::wstring_view a, std::wstring_view b) {
    return !a.empty() && !b.empty() && CompareStringOrdinal(a.data(), static_cast<int>(a.size()),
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
            if (++i == name.size() || name[i] < 0xdc00 || name[i] > 0xdfff) return false;
        } else if (c >= 0xdc00 && c <= 0xdfff) {
            return false;
        }
    }
    auto stem = name.substr(0, name.find(L'.'));
    while (!stem.empty() && stem.back() == L' ') stem.remove_suffix(1);
    for (auto device : {L"CON", L"PRN", L"AUX", L"NUL", L"CONIN$", L"CONOUT$"})
        if (same_name(stem, device)) return false;
    return !(stem.size() == 4 && std::wstring_view(L"123456789\u00b9\u00b2\u00b3").find(stem[3]) != name.npos
            && (same_name(stem.substr(0, 3), L"COM") || same_name(stem.substr(0, 3), L"LPT")));
}

struct Offer {
    enum Phase { Dragging, Dropping, Revoked } phase = Dragging;
    struct Entry { std::wstring name; uint64_t size; };
    std::vector<Entry> files;
    ReadRange read;
    Cancelled cancelled;
    void* context;
    bool reading = false;

    bool active() {
        if (phase != Revoked && cancelled(context)) revoke();
        return phase != Revoked;
    }
    void revoke() {
        phase = Revoked;
        read = nullptr;
        cancelled = nullptr;
        context = nullptr;
    }
};

template<class T> struct Release {
    void operator()(T* object) const { object->Release(); }
};

template<class Derived, class Interface> class Com : public Interface {
    ULONG refs_ = 1;
public:
    ULONG STDMETHODCALLTYPE AddRef() override { return ++refs_; }
    ULONG STDMETHODCALLTYPE Release() override {
        const auto count = --refs_;
        if (!count) delete static_cast<Derived*>(this);
        return count;
    }
};

class Stream final : public Com<Stream, IStream> {
    std::shared_ptr<Offer> offer_;
    unsigned index_;
    uint64_t pos_;
    const auto& file() const { return offer_->files[index_]; }
public:
    Stream(std::shared_ptr<Offer> offer, unsigned index, uint64_t position = 0)
        : offer_(std::move(offer)), index_(index), pos_(position) {}
    HRESULT STDMETHODCALLTYPE QueryInterface(REFIID iid, void** out) override {
        if (!out) return E_POINTER;
        *out = nullptr;
        if (iid != IID_IUnknown && iid != IID_IStream && iid != IID_ISequentialStream)
            return E_NOINTERFACE;
        *out = static_cast<IStream*>(this);
        AddRef();
        return S_OK;
    }
    HRESULT STDMETHODCALLTYPE Read(void* out, ULONG count, ULONG* got) override {
        if (got) *got = 0;
        if (!out && count) return STG_E_INVALIDPOINTER;
        if (offer_->reading) return E_UNEXPECTED;
        if (!offer_->active()) return STG_E_REVERTED;
        if (!count) return S_OK;
        if (offer_->phase != Offer::Dropping) return STG_E_ACCESSDENIED;
        if (pos_ >= file().size) return S_FALSE;
        const auto wanted = static_cast<ULONG>(std::min<uint64_t>(count, file().size - pos_));
        ULONG total = 0;
        HRESULT hr = wanted == count ? S_OK : S_FALSE;
        offer_->reading = true;
        while (total < wanted) {
            const ULONG chunk = std::min(max_read, wanted - total);
            const bool ok = offer_->read(offer_->context, index_, pos_, chunk, static_cast<BYTE*>(out) + total);
            if (!offer_->active()) { hr = STG_E_REVERTED; break; }
            if (!ok) { hr = STG_E_READFAULT; break; }
            pos_ += chunk;
            total += chunk;
        }
        offer_->reading = false;
        if (got) *got = total;
        return hr;
    }
    HRESULT STDMETHODCALLTYPE Seek(LARGE_INTEGER delta, DWORD origin, ULARGE_INTEGER* result) override {
        if (offer_->reading) return E_UNEXPECTED;
        if (!offer_->active()) return STG_E_REVERTED;
        uint64_t base = 0;
        switch (origin) {
        case STREAM_SEEK_SET: break;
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
    HRESULT STDMETHODCALLTYPE CopyTo(IStream* target, ULARGE_INTEGER count,
                                     ULARGE_INTEGER* read, ULARGE_INTEGER* written) override {
        if (read) read->QuadPart = 0;
        if (written) written->QuadPart = 0;
        if (!target) return STG_E_INVALIDPOINTER;
        if (target == this) return STG_E_INVALIDFUNCTION;
        if (!offer_->active()) return STG_E_REVERTED;
        BYTE buffer[64 * 1024];
        uint64_t in = 0, out = 0;
        HRESULT hr = S_OK;
        while (in < count.QuadPart) {
            ULONG got = 0, put = 0;
            hr = Read(buffer, static_cast<ULONG>(std::min<uint64_t>(sizeof buffer, count.QuadPart - in)), &got);
            in += got;
            if (got) {
                const auto write_hr = target->Write(buffer, got, &put);
                out += put;
                if (FAILED(write_hr)) { hr = write_hr; break; }
                if (put != got) { hr = STG_E_MEDIUMFULL; break; }
            }
            if (hr != S_OK) break;
        }
        if (read) read->QuadPart = in;
        if (written) written->QuadPart = out;
        return hr;
    }
    HRESULT STDMETHODCALLTYPE Stat(STATSTG* stat, DWORD flags) override {
        if (!stat) return STG_E_INVALIDPOINTER;
        *stat = {};
        if (flags != STATFLAG_DEFAULT && flags != STATFLAG_NONAME && flags != STATFLAG_NOOPEN)
            return STG_E_INVALIDFLAG;
        if (!offer_->active()) return STG_E_REVERTED;
        if (flags != STATFLAG_NONAME) {
            stat->pwcsName = static_cast<wchar_t*>(CoTaskMemAlloc((file().name.size() + 1) * sizeof(wchar_t)));
            if (!stat->pwcsName) return E_OUTOFMEMORY;
            std::copy_n(file().name.c_str(), file().name.size() + 1, stat->pwcsName);
        }
        stat->type = STGTY_STREAM;
        stat->grfMode = STGM_READ;
        stat->cbSize.QuadPart = file().size;
        return S_OK;
    }
    HRESULT STDMETHODCALLTYPE Clone(IStream** clone) override {
        if (!clone) return E_POINTER;
        *clone = nullptr;
        if (!offer_->active()) return STG_E_REVERTED;
        *clone = new (std::nothrow) Stream(offer_, index_, pos_);
        return *clone ? S_OK : E_OUTOFMEMORY;
    }
    HRESULT STDMETHODCALLTYPE Write(const void*, ULONG, ULONG* put) override {
        if (put) *put = 0;
        return STG_E_ACCESSDENIED;
    }
    HRESULT STDMETHODCALLTYPE SetSize(ULARGE_INTEGER) override { return STG_E_ACCESSDENIED; }
    HRESULT STDMETHODCALLTYPE Commit(DWORD) override { return STG_E_ACCESSDENIED; }
    HRESULT STDMETHODCALLTYPE Revert() override { return STG_E_ACCESSDENIED; }
    HRESULT STDMETHODCALLTYPE LockRegion(ULARGE_INTEGER, ULARGE_INTEGER, DWORD) override { return STG_E_INVALIDFUNCTION; }
    HRESULT STDMETHODCALLTYPE UnlockRegion(ULARGE_INTEGER, ULARGE_INTEGER, DWORD) override { return STG_E_INVALIDFUNCTION; }
};

class Data final : public Com<Data, IDataObject> {
    std::shared_ptr<Offer> offer_;
    enum { Descriptor, Contents, Preferred, Count };
    FORMATETC formats_[Count]{};
    HRESULT find(const FORMATETC* request, size_t& index) {
        if (!request) return E_POINTER;
        for (index = 0; index < Count; ++index) {
            const auto& fmt = formats_[index];
            if (fmt.cfFormat != request->cfFormat) continue;
            if (request->ptd) return DV_E_DVTARGETDEVICE;
            if (request->dwAspect != DVASPECT_CONTENT) return DV_E_DVASPECT;
            if (!(request->tymed & fmt.tymed)) return DV_E_TYMED;
            if (index == Contents ? request->lindex < 0 ||
                static_cast<size_t>(request->lindex) >= offer_->files.size() : request->lindex != -1)
                return DV_E_LINDEX;
            return offer_->active() ? S_OK : STG_E_REVERTED;
        }
        return DV_E_FORMATETC;
    }
public:
    explicit Data(std::shared_ptr<Offer> offer) : offer_(std::move(offer)) {}
    HRESULT init() {
        const wchar_t* names[Count]{L"FileGroupDescriptorW", L"FileContents", L"Preferred DropEffect"};
        for (size_t i = 0; i < Count; ++i) {
            const auto cf = RegisterClipboardFormatW(names[i]);
            if (!cf) return E_FAIL;
            formats_[i] = {static_cast<CLIPFORMAT>(cf), nullptr, DVASPECT_CONTENT,
                           i == Contents ? 0L : -1L, i == Contents ? TYMED_ISTREAM : TYMED_HGLOBAL};
        }
        return S_OK;
    }
    HRESULT STDMETHODCALLTYPE QueryInterface(REFIID iid, void** out) override {
        if (!out) return E_POINTER;
        *out = nullptr;
        if (iid != IID_IUnknown && iid != IID_IDataObject) return E_NOINTERFACE;
        *out = static_cast<IDataObject*>(this);
        AddRef();
        return S_OK;
    }
    HRESULT STDMETHODCALLTYPE QueryGetData(FORMATETC* request) override {
        size_t index;
        return find(request, index);
    }
    HRESULT STDMETHODCALLTYPE GetData(FORMATETC* request, STGMEDIUM* medium) override {
        if (!medium) return E_POINTER;
        *medium = {};
        size_t index;
        const auto hr = find(request, index);
        if (FAILED(hr)) return hr;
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
        const auto global = GlobalAlloc(GMEM_MOVEABLE | GMEM_ZEROINIT, bytes);
        if (!global) return E_OUTOFMEMORY;
        auto buffer = GlobalLock(global);
        if (!buffer) { GlobalFree(global); return E_OUTOFMEMORY; }
        if (index == Preferred) {
            *static_cast<DWORD*>(buffer) = DROPEFFECT_COPY;
        } else {
            *static_cast<UINT*>(buffer) = static_cast<UINT>(count);
            auto desc = reinterpret_cast<FILEDESCRIPTORW*>(static_cast<BYTE*>(buffer) +
                offsetof(FILEGROUPDESCRIPTORW, fgd));
            for (size_t i = 0; i < count; ++i) {
                const auto& file = offer_->files[i];
                desc[i].dwFlags = FD_FILESIZE | FD_ATTRIBUTES | FD_UNICODE;
                desc[i].dwFileAttributes = FILE_ATTRIBUTE_NORMAL;
                desc[i].nFileSizeHigh = static_cast<DWORD>(file.size >> 32);
                desc[i].nFileSizeLow = static_cast<DWORD>(file.size);
                std::copy(file.name.begin(), file.name.end(), desc[i].cFileName);
            }
        }
        GlobalUnlock(global);
        medium->tymed = TYMED_HGLOBAL;
        medium->hGlobal = global;
        return S_OK;
    }
    HRESULT STDMETHODCALLTYPE EnumFormatEtc(DWORD direction, IEnumFORMATETC** out) override {
        if (!out) return E_POINTER;
        *out = nullptr;
        if (direction != DATADIR_GET) return E_NOTIMPL;
        if (!offer_->active()) return STG_E_REVERTED;
        return SHCreateStdEnumFmtEtc(Count, formats_, out);
    }
    HRESULT STDMETHODCALLTYPE GetDataHere(FORMATETC*, STGMEDIUM*) override { return E_NOTIMPL; }
    HRESULT STDMETHODCALLTYPE GetCanonicalFormatEtc(FORMATETC*, FORMATETC* out) override {
        if (!out) return E_POINTER;
        *out = {};
        return DATA_S_SAMEFORMATETC;
    }
    HRESULT STDMETHODCALLTYPE SetData(FORMATETC*, STGMEDIUM*, BOOL) override { return E_NOTIMPL; }
    HRESULT STDMETHODCALLTYPE DAdvise(FORMATETC*, DWORD, IAdviseSink*, DWORD*) override { return OLE_E_ADVISENOTSUPPORTED; }
    HRESULT STDMETHODCALLTYPE DUnadvise(DWORD) override { return OLE_E_ADVISENOTSUPPORTED; }
    HRESULT STDMETHODCALLTYPE EnumDAdvise(IEnumSTATDATA** out) override {
        if (out) *out = nullptr;
        return OLE_E_ADVISENOTSUPPORTED;
    }
};

class Source final : public Com<Source, IDropSource> {
    std::shared_ptr<Offer> offer_;
public:
    explicit Source(std::shared_ptr<Offer> offer) : offer_(std::move(offer)) {}
    HRESULT STDMETHODCALLTYPE QueryInterface(REFIID iid, void** out) override {
        if (!out) return E_POINTER;
        *out = nullptr;
        if (iid != IID_IUnknown && iid != IID_IDropSource) return E_NOINTERFACE;
        *out = static_cast<IDropSource*>(this);
        AddRef();
        return S_OK;
    }
    HRESULT STDMETHODCALLTYPE QueryContinueDrag(BOOL escape, DWORD keys) override {
        if (escape || (keys & (MK_RBUTTON | MK_MBUTTON | MK_XBUTTON1 | MK_XBUTTON2)) || !offer_->active()) {
            offer_->revoke();
            return DRAGDROP_S_CANCEL;
        }
        if (offer_->phase == Offer::Dragging && (keys & MK_LBUTTON)) return S_OK;
        offer_->phase = Offer::Dropping;
        return DRAGDROP_S_DROP;
    }
    HRESULT STDMETHODCALLTYPE GiveFeedback(DWORD) override { return DRAGDROP_S_USEDEFAULTCURSORS; }
};

thread_local bool running = false;

// The modal-loop seam lets the isolated test drive gesture transitions without
// posting or injecting mouse events. It is not part of the public interface.
template<class Button, class DragLoop>
HRESULT run(const File* files, unsigned count, ReadRange read, Cancelled cancelled,
            void* context, Button&& left_down, DragLoop&& drag) noexcept {
    if (running) return RPC_E_CALL_REJECTED;
    if (!files || !count || count > max_files || !read || !cancelled) return E_INVALIDARG;
    struct Running { Running() { running = true; } ~Running() { running = false; } } busy;
    if (!left_down() || cancelled(context)) return DRAGDROP_S_CANCEL;
    try {
        auto offer = std::make_shared<Offer>();
        offer->read = read;
        offer->cancelled = cancelled;
        offer->context = context;
        offer->files.reserve(count);
        for (unsigned i = 0; i < count; ++i) {
            if (!files[i].name || files[i].size > max_offset) return E_INVALIDARG;
            size_t length = 0;
            while (length <= max_name && files[i].name[length]) ++length;
            const std::wstring_view name(files[i].name, length);
            if (!valid_name(name)) return E_INVALIDARG;
            for (const auto& prior : offer->files)
                if (same_name(prior.name, name)) return E_INVALIDARG;
            offer->files.push_back({std::wstring(name), files[i].size});
        }
        const auto init = OleInitialize(nullptr);
        if (FAILED(init)) return init;
        struct OleScope { ~OleScope() { OleUninitialize(); } } ole;
        const std::unique_ptr<Data, Release<Data>> data(new Data(offer));
        const auto hr = data->init();
        if (FAILED(hr)) return hr;
        const std::unique_ptr<Source, Release<Source>> source(new Source(offer));
        if (!offer->active()) return DRAGDROP_S_CANCEL;
        // Revoke before releasing our COM refs, including during unwinding.
        struct Revoke { Offer& offer; ~Revoke() { offer.revoke(); } } revoke{*offer};
        DWORD effect = DROPEFFECT_NONE;
        // Do not infer an initial pressed state from QueryContinueDrag: OLE
        // can first call it on a transition (i.e. release).
        if (!left_down()) return DRAGDROP_S_CANCEL;
        const auto result = drag(data.get(), source.get(), DROPEFFECT_COPY, &effect);
        if (FAILED(result)) return result;
        return result == DRAGDROP_S_DROP && effect == DROPEFFECT_COPY && offer->phase == Offer::Dropping
            ? DRAGDROP_S_DROP : DRAGDROP_S_CANCEL;
    } catch (const std::bad_alloc&) {
        return E_OUTOFMEMORY;
    }
}
} // namespace

HRESULT handoff(const File* files, unsigned count, ReadRange read,
                Cancelled cancelled, void* context) noexcept {
    const auto left_down = [] {
        // GetAsyncKeyState uses physical buttons; OLE's MK_LBUTTON is logical.
        const int physical = GetSystemMetrics(SM_SWAPBUTTON) ? VK_RBUTTON : VK_LBUTTON;
        return (GetAsyncKeyState(physical) & 0x8000) != 0;
    };
    return run(files, count, read, cancelled, context, left_down, DoDragDrop);
}
} // namespace reverse_drag_ole
