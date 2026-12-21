# Win32 drop highlight — isolated proof

**Verdict: validated for GDI backing pixels and synthetic Win32 HWND routing; not validated for on-screen presentation or physical/OLE drag.**

The fixture pins two temporary directories with open Win32 handles (no delete sharing) and obtains their distinct file IDs from those handles. An app-owned, nonactivating topmost popup is placed on a supplied scratch hover rectangle. The indicator says “Drop here to copy into:” and names the bound scratch destination. Each generation gets a new HWND. Only an in-bounds left-button release dispatched to the currently armed, painted HWND retires it and emits one in-memory receipt with the bound generation, volume/file identity, and screen point. No bridge or transfer is called.

RustDesk's `flutter/lib/desktop/pages/file_manager_page.dart:189–199` toggles a mask around a file-manager pane. This spike borrows enter/exit feedback, not the pane or its destination semantics. The popup is a drop target we own, not an observer of Explorer's release.

```text
python -B spikes/reverse-drop-overlay/overlay_check.py
python -B spikes/reverse-drop-overlay/overlay_check.py --baseline
python -B spikes/reverse-drop-overlay/overlay_check.py --bmp path-to-proof.bmp
```

- Three runs passed on Windows xj-f. The disabled paint/receipt baseline exited 1 and failed the pixel and receipt assertions.
- Actual `WM_PAINT`/`BeginPaint` drew a 300×70 GDI bitmap. The harness checks highlight and fill colors, glyph pixels, and changed destination-label pixels on replacement. `--bmp` exports that backing bitmap, not a screen capture.
- The Win32 queue delivered releases through real window procedures. The active HWND produced one receipt with the second directory's identity and expected screen coordinates. Another HWND received its own release. Outside, duplicate, stale, cancelled, closed, and destroyed cases produced no additional receipt. The fixture closed the desktop and window station.
- The deliberately invisible private station did not synthesize paint on invalidation alone, so the fixture queues `WM_PAINT` explicitly. Window-DC `BitBlt` returned `ERROR_INVALID_HANDLE` (6) there. The test proves the GDI render, not final window compositing. `WM_NCHITTEST` was checked directly; posted mouse-up does not prove Windows selected this HWND for physical input, nor is such a message a security credential.
- No user pointer, focus or clipboard changes; no Explorer changes, production integration, or deployment. Foreground visibility, DPI/hover geometry from the real Shell, native capture/OLE handoff, and authenticated publication are separate gates.
