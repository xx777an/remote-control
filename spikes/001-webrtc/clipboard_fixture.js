'use strict';
// In-memory fixture: no OS clipboard access or background read/write.
const CLIP = 'clipboard:';
class ClipboardFixture {
  constructor(send, deliver) {
    this.send = send;
    this.deliver = deliver;
    this.reset();
  }
  reset() {
    this.local = this.remote = null;
    this.outgoing = this.incoming = 0;
  }
  packet(type, ...args) {
    this.send(CLIP + JSON.stringify([type, ...args]));
  }
  enable(on) {
    if (Boolean(this.local) === Boolean(on)) return;
    this.local = on ? globalThis.crypto.randomUUID() : null;
    this.incoming = this.outgoing = 0;
    this.packet('opt-in', this.local);
  }
  static valid(text) {
    return typeof text === 'string' && text.isWellFormed() && !text.includes('\u0000') &&
      new TextEncoder().encode(text).length <= 16384;
  }
  copy(text) {
    if (!this.local || !this.remote || !ClipboardFixture.valid(text)) return false;
    this.packet('text', this.local, this.remote, ++this.outgoing, text);
    return true;
  }
  receive(raw) {
    if (typeof raw !== 'string' || !raw.startsWith(CLIP) || raw.length > 100000) return false;
    let p;
    try { p = JSON.parse(raw.slice(CLIP.length)); } catch { return false; }
    if (!Array.isArray(p)) return false;
    if (p.length === 2 && p[0] === 'opt-in' && (p[1] === null ||
        typeof p[1] === 'string' && /^[a-f0-9-]{36}$/.test(p[1]))) {
      if (this.remote !== p[1]) {
        this.remote = p[1];
        this.incoming = 0;
        this.outgoing = 0;
      }
      return true;
    }
    if (p.length !== 5 || p[0] !== 'text' || !this.local || !this.remote ||
        p[1] !== this.remote || p[2] !== this.local || !Number.isSafeInteger(p[3]) ||
        p[3] <= this.incoming || !ClipboardFixture.valid(p[4])) return false;
    this.incoming = p[3];
    this.deliver(p[4]);
    return true;
  }
}
if (typeof module !== 'undefined') module.exports = {ClipboardFixture};
