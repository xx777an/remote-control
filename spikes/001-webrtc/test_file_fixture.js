const {test} = require('node:test');
const assert = require('node:assert/strict');
const crypto = require('node:crypto');
const {FileTransferFixture} = require('./file_fixture.js');

const sha = b => crypto.createHash('sha256').update(b).digest('hex');
const tick = () => new Promise(r => setTimeout(r, 0));

function pair(options = {}) {
  const toA = [], toB = [];
  const eventsA = [], eventsB = [];
  const a = new FileTransferFixture(p => toA.push(p), e => eventsA.push(e), options);
  const b = new FileTransferFixture(p => toB.push(p), e => eventsB.push(e), options);
  const drain = async () => {
    for (let i = 0; i < 60; i++) {
      while (toA.length) b.receive(toA.shift());
      while (toB.length) a.receive(toB.shift());
      await tick();
    }
  };
  return {a, b, toA, toB, eventsA, eventsB, drain};
}

test('opt-in gating: no transfer before both sides enable', async () => {
  const {a, b, drain} = pair();
  assert.equal(await a.offer('x.bin', new Uint8Array([1, 2, 3])), null);
  a.enable(true);
  await drain();
  assert.equal(b.ready(), false);
  assert.equal(await a.offer('x.bin', new Uint8Array([1, 2, 3])), null);
  b.enable(true);
  await drain();
  assert.equal(a.ready(), true);
});

test('byte-exact transfer with progress, digest verified on the receiving side', async () => {
  const {a, b, eventsA, eventsB, drain} = pair({chunk: 4096});
  a.enable(true); b.enable(true);
  await drain();
  const payload = crypto.randomBytes(9000);
  const id = await a.offer('样本.bin', payload);
  assert.ok(id);
  await drain();
  const complete = eventsB.find(e => e.type === 'complete');
  assert.ok(complete, 'receiver must report completion');
  assert.equal(Buffer.compare(Buffer.from(complete.bytes), payload), 0);
  assert.equal(complete.name, '样本.bin');
  const progress = eventsB.filter(e => e.type === 'progress');
  assert.ok(progress.length >= 2, 'progress must be reported more than once');
  assert.equal(progress.at(-1).received, payload.length);
  assert.ok(eventsA.some(e => e.type === 'sent' && e.size === payload.length));
  assert.equal(sha(Buffer.from(complete.bytes)), sha(payload));
});

test('duplicate name is refused instead of silently overwritten', async () => {
  const toA = [], toB = [], eventsA = [];
  let taken = false;
  const a = new FileTransferFixture(p => toA.push(p), e => eventsA.push(e), {exists: () => taken});
  const b = new FileTransferFixture(p => toB.push(p), () => {}, {exists: () => taken});
  a.enable(true); b.enable(true);
  const drain = async () => { for (let i = 0; i < 30; i++) { while (toA.length) b.receive(toA.shift()); while (toB.length) a.receive(toB.shift()); await tick(); } };
  await drain();
  taken = true;
  await a.offer('同名.txt', new Uint8Array([9]));
  await drain();
  const rejected = eventsA.find(e => e.type === 'rejected');
  assert.equal(rejected?.reason, 'conflict');
});

test('cancel mid-transfer discards the partial on both sides', async () => {
  const {a, b, toA, eventsA, eventsB, drain} = pair({chunk: 1024});
  a.enable(true); b.enable(true);
  await drain();
  const payload = crypto.randomBytes(64 * 1024);
  const id = await a.offer('大文件.bin', payload);
  // deliver only the accept frame, then cancel before any chunk arrives
  while (toA.length) {
    const frame = toA.shift();
    if (frame instanceof Uint8Array) break;
    b.receive(frame);
  }
  assert.ok(eventsB.some(e => e.type === 'accepted'));
  b.cancel(id);
  await drain();
  assert.ok(eventsB.some(e => e.type === 'cancelled'), 'receiver reports cancellation');
  assert.ok(eventsA.some(e => e.type === 'cancelled'), 'sender learns the transfer stopped');
  assert.equal(a.outbound, null);
  assert.equal(eventsB.some(e => e.type === 'complete'), false);
  assert.equal(b.inbound, null);
  assert.equal(a.pending, null);
});

test('tampered payload fails on digest and never reports completion', async () => {
  const toA = [], eventsB = [];
  let b;
  const a = new FileTransferFixture(frame => {
    if (frame instanceof Uint8Array) {
      const copy = Uint8Array.from(frame);
      copy[0] ^= 0xff;
      b.receive(copy);
      return;
    }
    b.receive(frame);
  }, () => {}, {chunk: 512});
  b = new FileTransferFixture(frame => toA.push(frame), event => eventsB.push(event), {chunk: 512});
  a.enable(true);
  b.enable(true);
  while (toA.length) a.receive(toA.shift());
  assert.equal(a.ready(), true);
  await a.offer('损坏.bin', crypto.randomBytes(2048));
  while (toA.length) a.receive(toA.shift());
  await new Promise(r => setTimeout(r, 200));
  assert.ok(eventsB.some(e => e.type === 'corrupt'), 'corrupted bytes must be reported');
  assert.equal(eventsB.some(e => e.type === 'complete'), false);
  assert.equal(b.inbound, null);
});

test('unsafe names, oversized offers and foreign packets are refused', async () => {
  const {a, b, drain} = pair({maxSize: 1024});
  a.enable(true); b.enable(true);
  await drain();
  for (const name of ['../evil', 'C:/evil', 'a\u0000b', '', '.', 'x'.repeat(200)]) {
    assert.equal(await a.offer(name, new Uint8Array([1])), null, name);
  }
  assert.equal(await a.offer('big.bin', new Uint8Array(2048)), null);
  assert.equal(b.receive('file:["offer","nope"]'), false);
  assert.equal(b.receive('clipboard:[]'), false);
  assert.equal(b.receive(new Uint8Array([1, 2, 3])), false);
  assert.equal(b.receive('x'.repeat(5000)), false);
});
