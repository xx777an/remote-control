# Native reverse drop: stock Explorer is not an exact-release authority

**Verdict: no-go with the documented source-side Win32/OLE/Shell APIs.** A normal native drag lets Explorer choose the target and perform the copy. The supported contract does not let the remote-control source obtain an authoritative, per-gesture destination directory identity before payload access and still perform its own safe publication. This is a conclusion about supported interfaces, not a claim about private Explorer internals or every Windows build.

| Candidate | What it actually proves or controls |
| --- | --- |
| `DoDragDrop` / `SHDoDragDrop`, `QueryContinueDrag`, `GiveFeedback` | Source can allow copy only and decide to drop or cancel. OLE dispatches `Drop` to the target; the source sees state/effects, not the chosen folder/item object. `SHDoDragDrop` adds Shell drag-source and image support, not destination identity.[1][17][18] |
| `IDropSourceNotify::DragEnterTarget` | Supplies an HWND of a **potential** target, not a release callback or an exact Shell tab/folder/child directory receipt.[6] |
| `IDataObject` / virtual files / feedback formats | `FileGroupDescriptorW` and `FileContents` expose source metadata and indexed bytes, not the target selected by Explorer. `CF_HDROP` supplies existing **source** paths. `Performed DropEffect`/`Logical Performed DropEffect`/`Paste Succeeded` report operation state; `TargetCLSID` identifies a class, not a directory instance. Drag descriptions and drag-image private formats are not a destination contract. Asynchronous extraction changes when reads run, not what they attest.[5][13][19] |
| `IDropTarget::Drop` / `RegisterDragDrop` | The actual drop callback goes to the registered target; it supplies a point, keys, data object and effect. `RegisterDragDrop` is registration for one's own target window (and reports already registered), not a listener on Explorer's registration. A target we control could resolve and pin its own destination there, ordered with its own view/hit changes.[2][4] |
| `IShellFolder::CreateViewObject` / `GetUIObjectOf` | Obtain an object for a folder/item already chosen by the caller. Invoking that target proves delivery to that object, not that Explorer chose the same object for the physical release.[11][12] |
| `IFileOperationProgressSink`, `ICopyHookW`, registered file drop handlers | `PreCopyItem` has a destination item, but the sink is attached to a particular `IFileOperation`, not to arbitrary stock Explorer operations. `ICopyHookW` concerns folder/printer operations, not a supported per-drop regular-file receipt. A file-type drop handler adds its own target via an in-process Shell extension, not a transparent observer on ordinary Explorer backgrounds or folders.[7][8][9] Microsoft limits the normal drop-handler registration to the applicable file type.[15] |

The project prototype makes this distinction concrete. In `tools/reverse_drag_ole.cpp:102–120,325–332,373–381`, the release state unlocks stream reads and OLE invokes the consumer; no pinned directory or prior destination receipt is involved. Even if we stage privately or delay reads until authorization, Explorer still controls destination creation, collision handling, final naming, and cleanup. Refusing a read is not equivalent to preventing destination-file creation (including for empty files), and `DROPEFFECT_COPY` is not our publish/rollback receipt. A watcher observing a path/filesystem write sees an effect, not advance authorization; a parallel Shell/Win32 hit test remains subject to the release blind interval.

Preserve the existing publisher semantics in `tools/rtc_drop_reverse.py:280–348`: bounded staging on the target volume, pinned local directory, one-shot generation-bound host grant ordered with lease revocation, local cancellation checks, no-replace per-file renames, rollback against the exact handles. This is **not** an indivisibly visible multi-file filesystem transaction. The remaining gap is earlier: `_gesture` still resolves after release (`:392–410`). Host authorization does not prove the destination, and pinning a directory after a guess only pins that guess.

**Decision when all constraints are hard:** reject an unproven stock Explorer/Desktop release before any payload reads or target writes; do not substitute a fresh point hit, default directory, silently delegated Explorer copy, or a panel. A cooperative destination could issue a one-use receipt binding session/gesture, actual drop, target view/hit generation and the pinned directory's volume/file ID before reading body bytes, and leave staging/publish to the bridge. That changes the stock-target constraint. Exposing virtual files directly to Explorer instead preserves the familiar gesture but trades away the app's exact-target proof and publication guarantees. Neither is a drop-in replacement for the requested combination.

## Rechecked on Windows

- `python -B spikes/exact-release-target/check.py`: all seven private-station assertions passed, including same-coordinate navigation and same-path replacement, and a change restored before the worker sampled that an HWND stamp plus matching endpoint observations missed.
- `python -B tools/reverse_drag_ole_test.py`: modal cancellation and isolated Shell folder target byte-copy passed. The fixture explicitly calls the Shell folder target; this is not a foreground drop into stock Explorer.
- `python -B -m unittest discover -s tools -p test_rtc_drop_reverse.py -v`: eight wire tests passed. `python -B -m unittest discover -s tools -p test_rtc_reverse_bridge.py -v`: five tests passed, including real-listener grant/revocation ordering, late collision rollback, and cancellation awaiting grant. Neither suite supplies stock release evidence.
- No production changes or deployment, and no new foreground test, hook, pointer movement, clipboard access, or modification of user windows. A synthetic target-owned receipt would prove a different architecture, not this gate.

## Sources

[1] https://learn.microsoft.com/en-us/windows/win32/api/ole2/nf-ole2-dodragdrop
[2] https://learn.microsoft.com/en-us/windows/win32/api/oleidl/nf-oleidl-idroptarget-drop
[4] https://learn.microsoft.com/en-us/windows/win32/api/ole2/nf-ole2-registerdragdrop
[5] https://learn.microsoft.com/en-us/windows/win32/shell/clipboard
[6] https://learn.microsoft.com/en-us/windows/win32/api/oleidl/nf-oleidl-idropsourcenotify-dragentertarget
[7] https://learn.microsoft.com/en-us/windows/win32/api/shobjidl_core/nf-shobjidl_core-ifileoperation-advise
[8] https://learn.microsoft.com/en-us/windows/win32/api/shobjidl_core/nf-shobjidl_core-ifileoperationprogresssink-precopyitem
[9] https://learn.microsoft.com/en-us/windows/win32/api/shlobj/nf-shlobj-icopyhookw-copycallback
[11] https://learn.microsoft.com/en-us/windows/win32/api/shobjidl_core/nf-shobjidl_core-ishellfolder-createviewobject
[12] https://learn.microsoft.com/en-us/windows/win32/api/shobjidl_core/nf-shobjidl_core-ishellfolder-getuiobjectof
[13] https://learn.microsoft.com/en-us/windows/win32/shell/datascenarios
[15] https://learn.microsoft.com/en-us/windows/win32/shell/how-to-create-drop-handlers
[17] https://learn.microsoft.com/en-us/windows/win32/api/oleidl/nf-oleidl-idropsource-querycontinuedrag
[18] https://learn.microsoft.com/en-us/windows/win32/api/shlobj_core/nf-shlobj_core-shdodragdrop
[19] https://learn.microsoft.com/en-us/windows/win32/api/shobjidl_core/nn-shobjidl_core-idroptargethelper
