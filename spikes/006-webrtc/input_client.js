/* Input client for the LAN trial page.
 *
 * Two mouse models, matching what UU exposes as 使用被控端鼠标 / 使用主控端鼠标:
 *   absolute — the viewer sends a cursor position; the cursor you see is the host's,
 *              so it inherits the whole video latency.
 *   game     — pointer lock + raw relative deltas, summed per animation frame, so the
 *              host cursor (and the game's raw input) moves with the viewer's hand and
 *              nothing waits for a frame to come back.
 *
 * Relative deltas are only ever SUMMED with a preceding relative delta; a button,
 * wheel or key edge always splits the batch so movement never crosses an edge.
 */
(function (global) {
  function createInputClient(opts) {
    var canvas = opts.canvas;
    var doc = opts.doc || global.document;
    var win = opts.win || global.window;
    var send = opts.send;                 // function(events) -> void, throws on backlog
    var status = opts.status || function () {};
    var onMove = opts.onMove || null;
    var state = {
      mode: 'absolute',              // usable the instant the window opens; F9 opts into relative
      gameWanted: !!opts.startGame,
      locked: false,
      sentRel: 0,
      sentAbs: 0,
      seq: 0,
    };
    var queue = [];
    var busy = false;
    var halted = false;
    var scheduled = false;
    var raf = win.requestAnimationFrame ? win.requestAnimationFrame.bind(win) : function (f) { setTimeout(f, 8); };

    function schedule() {
      if (scheduled || halted) return;
      scheduled = true;
      raf(function () { scheduled = false; pump(); });
    }

    function add(ev) {
      var tail = queue[queue.length - 1];
      if (ev[0] === 'm' && tail && tail[0] === 'm') queue[queue.length - 1] = ev;
      else if (ev[0] === 'r' && tail && tail[0] === 'r') queue[queue.length - 1] = ['r', tail[1] + ev[1], tail[2] + ev[2]];
      else queue.push(ev);
      // pointer motion coalesces into the next frame; anything with an edge (button,
      // wheel, key) goes out at once so it can never be reordered around movement
      if (ev[0] === 'g' || ev[0] === 'b' || ev[0] === 'w' || ev[0] === 'k' || ev[0] === 'reset') pump();
      else schedule();
    }

    function note() {
      status({
        mode: state.mode,
        locked: state.locked,
        rel: state.sentRel,
        abs: state.sentAbs,
      });
    }

    function pump() {
      if (halted || busy || !queue.length) return;
      busy = true;
      try {
        var batch = queue.splice(0, 100);
        var rels = 0, abss = 0;
        for (var i = 0; i < batch.length; i++) {
          if (batch[i][0] === 'r') rels++;
          else if (batch[i][0] === 'm') abss++;
        }
        send(batch);
        state.sentRel += rels;
        state.sentAbs += abss;
        if (rels || abss) note();
      } catch (e) {
        halted = true;
        queue = [];
        throw e;
      } finally {
        busy = false;
      }
      if (queue.length) schedule();
    }

    function clamp(v) {
      v = Math.round(v);
      return Math.abs(v) > 10000 ? (v > 0 ? 10000 : -10000) : v;
    }

    // Where the video actually sits inside the element: 'contain' letterboxes it, and a
    // HiDPI window scales CSS px against video px. Relative (pointer-lock) motion is
    // reported in CSS px, so it must be divided by this factor or the host cursor drifts.
    function fit() {
      var k = Math.min(canvas.clientWidth / canvas.width, canvas.clientHeight / canvas.height);
      if (!isFinite(k) || k <= 0) k = 1;
      return {
        k: k,
        ox: (canvas.clientWidth - canvas.width * k) / 2,
        oy: (canvas.clientHeight - canvas.height * k) / 2,
      };
    }

    function point(e) {
      var scaleFit = Math.min(canvas.clientWidth / canvas.width, canvas.clientHeight / canvas.height);
      return [
        Math.floor((e.clientX - (canvas.clientWidth - canvas.width * scaleFit) / 2) / scaleFit),
        Math.floor((e.clientY - (canvas.clientHeight - canvas.height * scaleFit) / 2) / scaleFit),
      ];
    }

    function setMode(mode) {
      if (mode === 'game') state.gameWanted = true;
      if (state.mode === mode) return;
      state.mode = mode;
      if (mode === 'game' && !state.locked) lock();
      note();
    }

    function lock() {
      if (!canvas.requestPointerLock) return false;
      try {
        var p = canvas.requestPointerLock({ unadjustedMovement: true });
        if (p && p.catch) p.catch(function () { canvas.requestPointerLock(); });
      } catch (e) {
        canvas.requestPointerLock();
      }
      return true;
    }

    function unlock() {
      if (doc.exitPointerLock) doc.exitPointerLock();
    }

    function onLockChange() {
      state.locked = !!doc.pointerLockElement;   // app-mode windows may lock a wrapper, not the canvas
      if (!state.locked) {
        add(['reset']);          // releasing buttons/keys across the edge keeps the host from sticking
        state.mode = 'absolute';
        add(['g', 0]);           // host restores pointer acceleration while the cursor is free
      } else {
        state.mode = 'game';
        add(['g', 1]);           // host turns pointer acceleration off: 1:1 deltas
      }
      note();
    }

    canvas.addEventListener('mousemove', function (e) {
      if (onMove) onMove(e);
      if (state.locked) {
        var k = fit().k;
        var dx = clamp((e.movementX || 0) / k), dy = clamp((e.movementY || 0) / k);
        if (dx || dy) add(['r', dx, dy]);
        return;
      }
      var p = point(e);
      add(['m', p[0], p[1]]);
    });

    canvas.addEventListener('mousedown', function (e) {
      // No click-to-capture: pressing Esc must leave the local cursor usable for the
      // desktop, otherwise the next click swallows it again and you cannot click anything.
      if (!state.locked) {
        var p = point(e);
        add(['m', p[0], p[1]]);
      }
      add(['b', e.button + 1, 1]);
      e.preventDefault();
    });

    win.addEventListener('mouseup', function (e) {
      add(['b', e.button + 1, 0]);
    });

    canvas.addEventListener('contextmenu', function (e) { e.preventDefault(); });

    canvas.addEventListener('wheel', function (e) {
      e.preventDefault();
      if (!state.locked) {
        var p = point(e);
        add(['m', p[0], p[1]]);
      }
      add(['w', -120 * Math.sign(e.deltaY)]);
    }, { passive: false });

    doc.addEventListener('keydown', function (e) {
      if (e.key === 'F9' || e.keyCode === 120) {
        e.preventDefault();
        if (state.locked || state.mode === 'game') {
          state.mode = 'absolute';
          state.gameWanted = false;
          add(['g', 0]);         // host restores pointer acceleration
          unlock();
        } else if (lock()) {      // only claim game mode if the lock request went out
          state.mode = 'game';
          state.gameWanted = true;
        }
        note();
        return;
      }
      e.preventDefault();
      add(['k', e.keyCode, 1]);
    });

    doc.addEventListener('keyup', function (e) {
      if (e.key === 'F9') return;
      e.preventDefault();
      add(['k', e.keyCode, 0]);
    });

    doc.addEventListener('pointerlockchange', onLockChange);
    doc.addEventListener('pointerlockerror', function () {
      state.mode = 'absolute';
      note();
    });

    win.addEventListener('blur', function () { add(['reset']); });

    note();
    return {
      state: state,
      add: add,
      pump: pump,
      setMode: setMode,
      lock: lock,
      unlock: unlock,
      pending: function () { return queue.slice(); },
      fit: fit,
    };
  }

  global.createInputClient = createInputClient;
})(typeof window !== 'undefined' ? window : globalThis);
