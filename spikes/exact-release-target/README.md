# Exact reverse-drag release target — validated spike, not integrated

Run from `C:/hermes/projects/remote-control`:

```sh
python -B spikes/exact-release-target/check.py
python -B tools/spike_s72_check.py
```

The new runner builds with Windhawk clang++ in Hermes scratch, runs a real `IExplorerBrowser` on a private window station, and checks that the dummy tree is restored. The fixture uses UI Automation to locate the folder item, MSAA to verify the hit, and the Shell folder view's PIDLs to resolve it. It does not switch the input desktop, interact with the user's windows, move the pointer, touch clipboard data, or read/copy a drop payload. The private station substitutes the fixture's known top-level window and bound surface for global `WindowFromPoint` and `IShellWindows` enumeration. It does not exercise the production resolver, Explorer tabs, or an actual mouse-up.

## Verdict

Two consecutive runs passed all seven checks. A coordinate-only comparison accepted a navigation from `A/Child` to `B/Child` under the same root and identical physical point `(72,89)` and displayed label. Holding the Shell view's canonical `IUnknown` in one STA distinguished the original view even after navigating back to the original path. An unchanged target still matched.

A directory swap at that same point left the fixture's root HWND, surface HWND, PID, Shell view HWND, COM identity and resolved path unchanged. Comparing `FileIdInfo` (volume serial and 128-bit file ID) with both directory handles held rejected the replacement. The probe's directory open is deliberately limited to its controlled scratch tree; it is not a substitute for component-wise pinning in production.

After restoring the original directory, the first and last full samples matched again. A cheap Win32 stamp taken during the swap has the same fields as one taken before or after it. This is a concrete counterexample to treating matching samples plus a Win32 mouse-up stamp as proof of the exact destination at mouse-up. The test does not claim that a particular Explorer event subscription would or would not see the swap. A TTL or quicker polling shortens this blind interval but does not eliminate it.

## Controller / bridge proposal (not implemented)

The viewer currently publishes only gesture ID and signed event coordinates (`spikes/005-video/cpp/vpldec/reverse_drag_handoff.hpp`, `reverse_release`); the bridge starts a one-shot resolver later (`tools/rtc_drop_reverse.py`, `resolve_destination` / `_gesture`). The resolver checks consistency between **its own** observations (`tools/rtc_drop_shell.cpp`, `resolve`); neither observation is tied to the button-up. A fresh matching path is not an authorization. RustDesk's file-manager `DropTarget` operates on a known pane (`refs/rustdesk-master/flutter/lib/desktop/pages/file_manager_page.dart:175–199`); it does not establish arbitrary Explorer point identity.

1. **Prepare before release.** Use a bounded destination-local STA broker. Bind a unique, short-lived candidate to session and gesture generations, the signed physical point, exact content HWND/root/owner, the canonical Shell view identity held in the same STA, and the hit kind plus folder/item identity. Resolve only supported Shell surfaces and hold a component-wise no-follow destination pin; retain the leaf ID. The controller sees an opaque candidate ID, not COM pointers or an authoritative path. A one-shot resolver cannot supply continuity of COM identity across processes. Clear on changed point, session/gesture, hit, or invalidation; unsupported or ambiguous surfaces never arm.
2. **Confirm without COM on the controller UI thread.** At button-up stamp the event point and exact Win32 hit/root/owner against the armed candidate. Forward `{session-generation, gesture, candidate-id, release-event-id, signed-x, signed-y, native-hit}` on the local channel. This is a fast reject check only. Require an authoritative destination-side drop event or a target-side release receipt serialized with changes to that view/hit. Bind that proof to the same candidate and an ordered view/hit epoch. Observed event hooks and matching snapshots alone are not proof that the epoch covers all changes. If this receipt cannot be obtained (including unsupported stock Explorer surfaces), reject rather than retry with a new target.
3. **Validate and consume once.** Off the UI thread, redeem only a matching live receipt; recheck exact visibility, view/item identity and the pinned directory identity; timeout, mismatch, ambiguity, cancellation, replay, or a lost broker rejects before requesting file body or creating target files. Use the same pinned directory for staging/publication or verify its ID against the retained pin before any write. Do not re-resolve the release point to pick a replacement destination. Keep the existing host lease/commit grant as a separate condition, not a substitute for local target proof.

Next feasibility gate: on a dedicated interactive fixture, test a target-owned drop receipt ordered with tab/navigation and same-view item changes using event barriers. Include a switch-and-restore before the worker runs, an unclassified/unsupported target, and unchanged-view success. Observe no body reads and no writes on rejected releases. No viewer, bridge or deployment changes were made here.
