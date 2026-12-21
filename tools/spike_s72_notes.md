# S7.2 Windows Shell destination hit-testing — partial

Run from the project root: `python -B tools/spike_s72_check.py`. The runner builds with the existing Windhawk clang++ into Hermes scratch, creates two dummy items, runs a time-bounded executable on a private window station/desktop, checks the exact resolved fixture paths and confirms the dummy contents are unchanged. It does not switch the input desktop, move the pointer, access the clipboard, transfer or copy a dropped file, or contact another machine.

| Question | Windows result |
|---|---|
| Can a point identify a folder icon or blank file-view space? | A real in-process Shell icon view (`IExplorerBrowser::GetCurrentView`)[4] exposed `DirectUIHWND`, not `SysListView32`. UIA found two ListItems and supplied their fixture sample positions and the list bounds. `AccessibleObjectFromWindow(OBJID_CLIENT)` and `accHitTest`[12][13] returned list-item role 34 over Child and File.txt, and list SELF (role 33) at a blank point. `IFolderView` item PIDLs and `SIGDN_FILESYSPATH`[7] resolved Child to its exact directory and blank to the exact current directory. File.txt rejected without fallback. Blank also requires no overlap with an enumerated item rectangle. |
| Can it reject the black bars and untrusted targets? | Arithmetic checks covered letterbox, right/bottom exclusion, invalid output bounds and negative output origin. Covered and off-view points rejected using a fixture-only rectangular Z-order check. The reparse result tests the final-component attribute predicate, not a real junction or a path walk. |
| Does it prove stock Explorer or the desktop? | No. On the private non-input desktop, `WindowFromPoint`[10] returned null and global UIA `ElementFromPoint`[9] did not yield the required list item in the probe. Bound MSAA worked. The Desktop known-folder call[11] returned a nonempty path; it did not prove a hit on desktop wallpaper, Explorer tab binding, Explorer cross-process behavior, mixed-DPI runtime or actual drag/drop. |

Latest verification: two consecutive `S72_PRIVATE_SHELL_PASS cases=8 fixture unchanged` runs. The fixture currently expects exactly two items in icon view; it is not a general resolver.

## Design recommendation (not integrated)

1. Register an OLE `IDropTarget` on the Windows controller viewport.[8] Snapshot the actual presented video rectangle and the output topology/frame generation; map the release point into physical coordinates of the captured output, using half-open bounds and preserving signed origins. Reject letterbox rather than clamping like `main_ff.cpp:1531–1542`. Accept local `CF_HDROP` only, copy-only, and bind the drop request and any payload to the authorized session. RustDesk's local reference wraps file-manager panes in `DropTarget` (`refs/rustdesk-master/flutter/lib/desktop/pages/file_manager_page.dart:175–199`); that solves pane drag, not remote screen targeting.
2. In the controlled Windows interactive user session, use the actual point HWND to find a verified, visible Shell content surface; match the Explorer window through `IShellWindows`, then `IShellBrowser::QueryActiveShellView` → `IFolderView` and verify hit ancestry under that active view.[2][10]

   For desktop, discover the actual desktop view through `IShellWindows::FindWindowSW(SWC_DESKTOP)`[3] and require a positively identified background before resolving `FOLDERID_Desktop`.[11]

   Explorer chrome, other apps, unknown roles/providers, hidden tabs and virtual locations are not drop destinations. Do not choose the foreground Explorer arbitrarily. `GetItemPosition` supplies an upper-left point, not a hit region.[1]

   `LVM_HITTEST` is list-view-specific and its struct pointer is not automatically marshalled to another process.[5][6]
3. Use a bounded off-input-thread accessibility query scoped to the validated view. Resolve an item to a Shell PIDL only when the identity is unambiguous (the spike matched one exact normal display name; mismatches or duplicates reject). Never construct a path from the UI label. Require a filesystem folder and non-reparse components; reject unsupported providers, shortcuts, collisions and changed results rather than defaulting to Desktop/current folder. Details/grouped/empty views, Windows 11 tab changes, scroll, ambiguous labels, localized UI, desktop overlays and changed frame/layout need foreground acceptance before relying on this approach.
4. Resolve against what was presented; reject stale/changed output, view or target. Issue a short-lived host-owned destination bound to that drop and revalidate identity when committing; use handle-based no-follow traversal and staging/atomic no-replace publication. A final-component attribute check is not sufficient to stop ancestor junctions or races. If destination identity cannot be held/revalidated safely, reject. No generic click or Ctrl+V; no silent overwrite or fallback.

## Sources

[1] https://learn.microsoft.com/en-us/windows/win32/api/shobjidl_core/nf-shobjidl_core-ifolderview-getitemposition
[2] https://devblogs.microsoft.com/oldnewthing/20040720-00/?p=38393
[3] https://devblogs.microsoft.com/oldnewthing/20130318-00/?p=4933
[4] https://learn.microsoft.com/en-us/windows/win32/api/shobjidl_core/nf-shobjidl_core-iexplorerbrowser-getcurrentview
[5] https://learn.microsoft.com/en-us/windows/win32/controls/lvm-hittest
[6] https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-sendmessage
[7] https://learn.microsoft.com/en-us/windows/win32/api/shobjidl_core/ne-shobjidl_core-sigdn
[8] https://learn.microsoft.com/en-us/windows/win32/api/ole2/nf-ole2-registerdragdrop
[9] https://learn.microsoft.com/en-us/windows/win32/api/uiautomationclient/nf-uiautomationclient-iuiautomation-elementfrompoint
[10] https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-windowfrompoint
[11] https://learn.microsoft.com/en-us/windows/win32/api/shlobj_core/nf-shlobj_core-shgetknownfolderpath
[12] https://learn.microsoft.com/en-us/windows/win32/api/oleacc/nf-oleacc-iaccessible-acchittest
[13] https://learn.microsoft.com/en-us/windows/win32/api/oleacc/nf-oleacc-accessibleobjectfromwindow
