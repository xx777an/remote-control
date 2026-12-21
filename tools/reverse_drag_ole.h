#pragma once

#include <windows.h>
#include <cstdint>

namespace reverse_drag_ole {
struct File {
    const wchar_t* name;  // A single NUL-terminated Windows basename, not a path.
    uint64_t size;
};

using ReadRange = bool (*)(void* context, unsigned index, uint64_t offset,
                           unsigned count, void* out) noexcept;
using Cancelled = bool (*)(void* context) noexcept;

// Synchronous, on the viewer window's STA (balances its own OleInitialize).
// Invoke outside the input/window callback that observes the gesture, on the
// same UI thread, after authenticating a current offer and releasing capture.
// The local logical left button must still be down; no events are synthesized. The
// caller must suspend remote input forwarding and handle session/gesture
// cleanup around this nested message loop. No concurrent handoff on this STA.
// Keep context alive through return. Cancelled is required and must be fast;
// it is checked before entry, on OLE gesture callbacks, and around reads. A
// cancellation does not forcibly interrupt an idle OLE loop or blocked target.
// ReadRange fills exactly count bytes (1..256 KiB) or returns false. Bound its
// wait and do not pump messages or reenter the component from either callback.
// Metadata/streams are available to the drop target before release; body reads
// are allowed only after a valid release and are revoked on return. Supports
// synchronous targets only. No clipboard access and no local-path exposure.
// DRAGDROP_S_DROP means the target reported COPY, DRAGDROP_S_CANCEL means no
// confirmed copy; errors are returned as failing HRESULTs.
HRESULT handoff(const File* files, unsigned count, ReadRange read,
                Cancelled cancelled, void* context) noexcept;
} // namespace reverse_drag_ole
