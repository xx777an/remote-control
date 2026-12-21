// Compiled only by reverse_drag_ole_test.py. Include the source to drive just
// the modal-loop boundary without synthesizing input on any desktop.
#include "reverse_drag_ole.cpp"

#include <cstdio>
#include <cstdlib>
#include <cwchar>

#define CHECK(x) do { if (!(x)) { std::fprintf(stderr, "line %d: %s%c", __LINE__, #x, 10); std::abort(); } } while (0)

using namespace reverse_drag_ole;
namespace {
bool button_down() { return true; }
bool button_up() { return false; }
constexpr uint64_t size = 2 * 262144 + 7;
struct TestState { unsigned calls = 0; bool cancelled = false; bool fail = false; bool cancel_on_read = false; };
const File files[] = {{L"\u6587\u4ef6.txt", size}, {L"empty.txt", 0}};

bool read_range(void* context, unsigned index, uint64_t offset, unsigned count, void* out) noexcept {
    auto& state = *static_cast<TestState*>(context);
    CHECK(index == 0 && count && count <= 262144 && offset + count <= size);
    ++state.calls;
    if (state.cancel_on_read) state.cancelled = true;
    if (state.fail) return false;
    auto bytes = static_cast<unsigned char*>(out);
    for (unsigned i = 0; i < count; ++i) bytes[i] = (offset + i) % 251;
    return true;
}
bool cancelled(void* context) noexcept { return static_cast<TestState*>(context)->cancelled; }

FORMATETC format(const wchar_t* name, LONG index = -1, DWORD tymed = TYMED_HGLOBAL) {
    const auto cf = RegisterClipboardFormatW(name);
    CHECK(cf != 0);
    return {static_cast<CLIPFORMAT>(cf), nullptr, DVASPECT_CONTENT, index, tymed};
}

void virtual_copy() {
    TestState state;
    IStream* held = nullptr;
    IDataObject* held_data = nullptr;
    auto loop = [&](IDataObject* data, IDropSource* source, DWORD effects, DWORD* result) -> HRESULT {
        CHECK(effects == DROPEFFECT_COPY);
        CHECK(source->QueryContinueDrag(FALSE, MK_LBUTTON) == S_OK);
        CHECK(source->GiveFeedback(DROPEFFECT_COPY) == DRAGDROP_S_USEDEFAULTCURSORS);
        CHECK(run(files, 2, read_range, cancelled, &state, button_down, DoDragDrop) == RPC_E_CALL_REJECTED);
        FORMATETC hdrop{CF_HDROP, nullptr, DVASPECT_CONTENT, -1, TYMED_HGLOBAL};
        CHECK(data->QueryGetData(&hdrop) == DV_E_FORMATETC);
        auto descriptors = format(L"FileGroupDescriptorW");
        STGMEDIUM medium{};
        CHECK(data->GetData(&descriptors, &medium) == S_OK && medium.tymed == TYMED_HGLOBAL);
        auto group = static_cast<FILEGROUPDESCRIPTORW*>(GlobalLock(medium.hGlobal));
        CHECK(group && group->cItems == 2);
        CHECK(std::wcscmp(group->fgd[0].cFileName, files[0].name) == 0 && group->fgd[0].nFileSizeLow == size);
        GlobalUnlock(medium.hGlobal);
        ReleaseStgMedium(&medium);
        auto preferred = format(L"Preferred DropEffect");
        CHECK(data->GetData(&preferred, &medium) == S_OK);
        auto effect = static_cast<DWORD*>(GlobalLock(medium.hGlobal));
        CHECK(effect && *effect == DROPEFFECT_COPY);
        GlobalUnlock(medium.hGlobal);
        ReleaseStgMedium(&medium);
        auto stream = format(L"FileContents", 2, TYMED_ISTREAM);
        CHECK(data->QueryGetData(&stream) == DV_E_LINDEX);
        stream.lindex = 0;
        stream.tymed = TYMED_HGLOBAL;
        CHECK(data->QueryGetData(&stream) == DV_E_TYMED);
        stream.tymed = TYMED_ISTREAM;
        CHECK(data->GetData(&stream, &medium) == S_OK && medium.tymed == TYMED_ISTREAM);
        held = medium.pstm;
        held->AddRef();
        ReleaseStgMedium(&medium);
        held_data = data;
        data->AddRef();
        STATSTG stat{};
        CHECK(held->Stat(&stat, STATFLAG_NONAME) == S_OK && stat.cbSize.QuadPart == size);
        unsigned char byte = 0;
        ULONG got = 9;
        CHECK(held->Read(&byte, 1, &got) == STG_E_ACCESSDENIED && got == 0 && state.calls == 0);
        CHECK(source->QueryContinueDrag(FALSE, 0) == DRAGDROP_S_DROP);
        std::vector<unsigned char> bytes(size + 1);
        CHECK(held->Read(bytes.data(), static_cast<ULONG>(bytes.size()), &got) == S_FALSE);
        CHECK(got == size && state.calls == 3);
        for (uint64_t i = 0; i < size; ++i) CHECK(bytes[i] == i % 251);
        LARGE_INTEGER end{};
        end.QuadPart = -1;
        CHECK(held->Seek(end, STREAM_SEEK_END, nullptr) == S_OK);
        IStream* clone = nullptr;
        CHECK(held->Clone(&clone) == S_OK);
        state.fail = true;
        CHECK(held->Read(&byte, 1, &got) == STG_E_READFAULT && got == 0);
        state.fail = false;
        CHECK(clone->Read(&byte, 1, &got) == S_OK && got == 1 && byte == (size - 1) % 251);
        clone->Release();
        stream.lindex = 1;
        CHECK(data->GetData(&stream, &medium) == S_OK);
        CHECK(medium.pstm->Read(&byte, 1, &got) == S_FALSE && got == 0 && state.calls == 5);
        ReleaseStgMedium(&medium);
        *result = DROPEFFECT_COPY;
        return DRAGDROP_S_DROP;
    };
    CHECK(run(files, 2, read_range, cancelled, &state, button_down, loop) == DRAGDROP_S_DROP);
    unsigned char byte{};
    ULONG got = 9;
    CHECK(held->Read(&byte, 1, &got) == STG_E_REVERTED && got == 0 && state.calls == 5);
    STGMEDIUM medium{};
    auto format_ = format(L"FileContents", 0, TYMED_ISTREAM);
    CHECK(held_data->GetData(&format_, &medium) == STG_E_REVERTED);
    held->Release();
    held_data->Release();
}

void cancellations() {
    TestState state;
    for (int reason = 1; reason <= 3; ++reason) {
        auto loop = [&](IDataObject*, IDropSource* source, DWORD, DWORD*) -> HRESULT {
            CHECK(source->QueryContinueDrag(FALSE, MK_LBUTTON) == S_OK);
            if (reason == 3) state.cancelled = true;
            CHECK(source->QueryContinueDrag(reason == 1, reason == 2 ? MK_RBUTTON : 0) == DRAGDROP_S_CANCEL);
            state.cancelled = false;
            CHECK(source->QueryContinueDrag(FALSE, MK_LBUTTON) == DRAGDROP_S_CANCEL);
            return DRAGDROP_S_CANCEL;
        };
        CHECK(run(files, 2, read_range, cancelled, &state, button_down, loop) == DRAGDROP_S_CANCEL);
    }
    auto never = [](IDataObject*, IDropSource*, DWORD, DWORD*) -> HRESULT { CHECK(false); return E_FAIL; };
    CHECK(run(files, 2, read_range, cancelled, &state, button_up, never) == DRAGDROP_S_CANCEL);
    unsigned samples = 0;
    const auto released_before_modal = [&] { return ++samples == 1; };
    CHECK(run(files, 2, read_range, cancelled, &state, released_before_modal, never) == DRAGDROP_S_CANCEL);
    CHECK(samples == 2);
    state.cancelled = true;
    CHECK(run(files, 2, read_range, cancelled, &state, button_down, never) == DRAGDROP_S_CANCEL);
    state.cancelled = false;
    for (auto invalid : {L"..", L"a/b.txt", L"c:stream", L"NUL.txt", L"bad. "}) {
        const File bad[]{ {invalid, 1} };
        CHECK(run(bad, 1, read_range, cancelled, &state, button_down, never) == E_INVALIDARG);
    }
    const File duplicate[]{{L"one.txt", 1}, {L"ONE.txt", 2}};
    CHECK(run(duplicate, 2, read_range, cancelled, &state, button_down, never) == E_INVALIDARG);
    const auto unconfirmed_copy = [](IDataObject*, IDropSource* source, DWORD, DWORD* result) -> HRESULT {
        CHECK(source->QueryContinueDrag(FALSE, 0) == DRAGDROP_S_DROP);
        *result = DROPEFFECT_MOVE;
        return DRAGDROP_S_DROP;
    };
    CHECK(run(files, 2, read_range, cancelled, &state, button_down, unconfirmed_copy) == DRAGDROP_S_CANCEL);
    CHECK(state.calls == 0);
    // No real input: enqueue Escape into only this private STA's queue.
    MSG message{};
    PeekMessageW(&message, nullptr, 0, 0, PM_NOREMOVE);
    CHECK(PostThreadMessageW(GetCurrentThreadId(), WM_KEYDOWN, VK_ESCAPE, 1));
    CHECK(run(files, 2, read_range, cancelled, &state, button_down, DoDragDrop) == DRAGDROP_S_CANCEL);
    CHECK(handoff(files, 2, read_range, cancelled, &state) == DRAGDROP_S_CANCEL);
    CHECK(state.calls == 0);
}
void shell_copy(const wchar_t* folder) {
    TestState state;
    const auto loop = [&](IDataObject* data, IDropSource* source, DWORD effects, DWORD* result) -> HRESULT {
        PIDLIST_ABSOLUTE pidl = nullptr;
        CHECK(SHParseDisplayName(folder, nullptr, &pidl, 0, nullptr) == S_OK);
        IShellFolder* parent = nullptr;
        PCUITEMID_CHILD child = nullptr;
        CHECK(SHBindToParent(pidl, IID_IShellFolder, reinterpret_cast<void**>(&parent), &child) == S_OK);
        IDropTarget* target = nullptr;
        CHECK(parent->GetUIObjectOf(nullptr, 1, &child, IID_IDropTarget, nullptr,
                                    reinterpret_cast<void**>(&target)) == S_OK);
        parent->Release();
        CoTaskMemFree(pidl);
        POINTL point{};
        *result = effects;
        CHECK(source->QueryContinueDrag(FALSE, MK_LBUTTON) == S_OK);
        CHECK(target->DragEnter(data, MK_LBUTTON, point, result) == S_OK);
        CHECK(*result == DROPEFFECT_COPY && state.calls == 0);
        CHECK(source->QueryContinueDrag(FALSE, 0) == DRAGDROP_S_DROP);
        *result = effects;
        CHECK(target->Drop(data, 0, point, result) == S_OK);
        target->Release();
        CHECK(state.calls > 0);
        return DRAGDROP_S_DROP;
    };
    CHECK(run(files, 2, read_range, cancelled, &state, button_down, loop) == DRAGDROP_S_DROP);
}

void revoke_during_read() {
    TestState state;
    state.cancel_on_read = true;
    const auto loop = [&](IDataObject* data, IDropSource* source, DWORD, DWORD* result) -> HRESULT {
        auto request = format(L"FileContents", 0, TYMED_ISTREAM);
        STGMEDIUM medium{};
        CHECK(data->GetData(&request, &medium) == S_OK);
        CHECK(source->QueryContinueDrag(FALSE, 0) == DRAGDROP_S_DROP);
        std::vector<unsigned char> buffer(size);
        ULONG got = 9;
        CHECK(medium.pstm->Read(buffer.data(), static_cast<ULONG>(buffer.size()), &got) == STG_E_REVERTED);
        CHECK(got == 0 && state.calls == 1);
        state.cancelled = false;
        CHECK(medium.pstm->Read(buffer.data(), 1, &got) == STG_E_REVERTED && state.calls == 1);
        ReleaseStgMedium(&medium);
        *result = DROPEFFECT_COPY;
        return DRAGDROP_S_DROP;
    };
    CHECK(run(files, 2, read_range, cancelled, &state, button_down, loop) == DRAGDROP_S_CANCEL);
}
} // namespace

extern "C" __declspec(dllexport) void WINAPI reverse_drag_ole_test(const wchar_t* folder) {
    virtual_copy();
    cancellations();
    revoke_during_read();
    shell_copy(folder);
    std::puts("REVERSE_DRAG_OLE_PASS virtual copy, lifecycle, validation, modal cancellation, Shell drop target");
}
