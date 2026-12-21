// Relative (game) mouse aggregation: sums consecutive deltas, never crosses an edge.
const fs = require('node:fs'), vm = require('node:vm'), assert = require('node:assert/strict');
const src = fs.readFileSync(__dirname + '/input_client.js', 'utf8');

function harness(startGame) {
  const sent = [];
  const handlers = { canvas: {}, doc: {}, win: {} };
  const on = (bag) => (t, f) => { (bag[t] = bag[t] || []).push(f); };
  const frames = [];
  const canvas = {
    width: 1920, height: 1080, clientWidth: 1920, clientHeight: 1080,
    addEventListener: on(handlers.canvas),
    requestPointerLock() { lockedEl = canvas; fire('doc', 'pointerlockchange', {}); },
  };
  let lockedEl = null;
  const doc = {
    addEventListener: on(handlers.doc),
    get pointerLockElement() { return lockedEl; },
    exitPointerLock() { lockedEl = null; fire('doc', 'pointerlockchange', {}); },
  };
  const win = {
    addEventListener: on(handlers.win),
    requestAnimationFrame: (f) => { frames.push(f); return frames.length; },
    document: doc,
  };
  const fire = (bag, type, ev) => (handlers[bag][type] || []).forEach((f) => f(ev));
  const frame = () => { const pending = frames.splice(0); pending.forEach((f) => f(0)); };
  const ctx = { window: win, document: doc, globalThis: {}, queueMicrotask, setTimeout, Math, console };
  vm.runInNewContext(src, ctx);
  const client = ctx.window.createInputClient({
    canvas, doc, win, startGame,
    send: (batch) => sent.push(JSON.parse(JSON.stringify(batch))),
    status: () => {},
  });
  return { client, sent, fire, handlers, frame };
}

// 1. locked game mode: many raw deltas collapse into one summed relative event
{
  const h = harness(true);
  h.client.lock();
  assert.equal(h.client.state.locked, true, 'pointer lock acquired');
  for (const [dx, dy] of [[10, -4], [6, 2], [-3, 1]]) {
    h.fire('canvas', 'mousemove', { movementX: dx, movementY: dy, clientX: 0, clientY: 0 });
  }
  h.frame();
  const rel = h.sent.flat().filter((e) => e[0] === 'r');
  assert.equal(rel.length >= 1, true, 'relative events sent');
  const total = rel.reduce((a, e) => [a[0] + e[1], a[1] + e[2]], [0, 0]);
  assert.deepEqual(total, [13, -1], 'deltas summed, not overwritten');
  assert.equal(h.sent.flat().some((e) => e[0] === 'm'), false, 'no absolute moves while locked');
}

// 2. a button edge splits the batch: movement before it stays before it
{
  const h = harness(true);
  h.client.lock();
  h.fire('canvas', 'mousemove', { movementX: 5, movementY: 5 });
  h.fire('canvas', 'mousedown', { button: 0, clientX: 0, clientY: 0, preventDefault() {} });
  h.frame();
  h.fire('canvas', 'mousemove', { movementX: 7, movementY: 7 });
  h.frame();
  h.fire('win', 'mouseup', { button: 0 });
  const flat = h.sent.flat().map((e) => e[0] + (e[0] === 'b' ? e[2] : ''));
  const firstB = flat.indexOf('b1');
  assert.equal(flat.slice(0, firstB).includes('r'), true, 'movement before press');
  assert.equal(flat.slice(firstB).includes('r'), true, 'movement after press not merged backwards');
  const rels = h.sent.flat().filter((e) => e[0] === 'r');
  assert.deepEqual(rels.map((e) => [e[1], e[2]]), [[5, 5], [7, 7]], 'two batches, not one');
}

// 3. Escape is forwarded to the host like any other key (no local mode switch)
{
  const h = harness(true);
  h.client.lock();
  h.fire('doc', 'keydown', { key: 'Escape', keyCode: 27, preventDefault() {} });
  h.fire('doc', 'keyup', { key: 'Escape', keyCode: 27, preventDefault() {} });
  const keys = h.sent.flat().filter((e) => e[0] === 'k').map((e) => [e[1], e[2]]);
  assert.deepEqual(keys, [[27, 1], [27, 0]], 'Escape reaches the host');
  assert.equal(h.client.state.mode, 'game', 'Escape does not switch modes by itself');
}

// 4. Esc unlock returns to the desktop and a plain click must NOT re-capture
{
  const h = harness(true);
  h.client.lock();
  h.fire('canvas', 'mousedown', { button: 0, clientX: 0, clientY: 0, preventDefault() {} });
  h.client.unlock();
  const kinds = h.sent.flat().map((e) => e[0]);
  assert.equal(kinds.includes('reset'), true, 'reset sent on unlock');
  assert.equal(h.client.state.mode, 'absolute', 'desktop mode after Esc');
  assert.equal(h.client.state.locked, false, 'stays unlocked');
  assert.equal(h.sent.flat().some((e) => e[0] === 'g' && e[1] === 0), true, 'acceleration restored on host');
  h.fire('canvas', 'mousedown', { button: 0, clientX: 500, clientY: 300, preventDefault() {} });
  assert.equal(h.client.state.locked, false, 'a click does not steal the cursor back');
  const lastMouse = h.sent.flat().filter((e) => e[0] === 'm').at(-1);
  assert.deepEqual(lastMouse, ['m', 500, 300], 'click sends an absolute move instead');
  h.fire('doc', 'keydown', { key: 'F9', keyCode: 120, preventDefault() {} });
  assert.equal(h.client.state.mode, 'game', 'F9 re-enters game mouse');
  assert.equal(h.client.state.locked, true, 'F9 captures');
}

// 5. desktop mode is untouched: consecutive absolute moves still collapse to latest
{
  const h = harness(false);
  for (const x of [10, 20, 30]) h.fire('canvas', 'mousemove', { movementX: 1, movementY: 1, clientX: x, clientY: 5 });
  h.frame();
  const abs = h.sent.flat().filter((e) => e[0] === 'm');
  assert.deepEqual(abs, [['m', 30, 5]], 'latest absolute wins');
}

console.log('PASS: game mouse sums deltas, keeps button edges, forwards Escape, unlock reset, absolute unchanged');
// A viewer must be able to move the remote cursor the moment the window opens:
// game mode without a real pointer lock used to drop every mousemove.
{
  const h = harness(true);
  h.fire('canvas', 'mousemove', { movementX: 12, movementY: -8, clientX: 300, clientY: 200 });
  h.frame();
  const all = h.sent.flat();
  const abs = all.filter((e) => e[0] === 'm');
  assert.equal(h.client.state.mode, 'absolute', 'unlocked start stays absolute');
  assert.equal(h.client.state.locked, false, 'not locked yet');
  assert.equal(abs.length, 1, 'movement is sent as an absolute position, not dropped');
  console.log('PASS: unlocked start moves the cursor in absolute mode');
}
