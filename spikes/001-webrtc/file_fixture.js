'use strict';
// In-memory file-transfer fixture over a DataChannel. No filesystem, no OS access.
// Control messages are strings prefixed with "file:"; payload chunks are raw binary frames.
const FILE = 'file:';
const NAME = /^[^/\\\u0000-\u001f<>:"|?*]{1,180}$/;
const HEX64 = /^[a-f0-9]{64}$/;
const validName = value => typeof value === 'string' && NAME.test(value) &&
  value !== '.' && value !== '..' && !value.endsWith(' ') && !value.endsWith('.');

function toBytes(value) {
  if (value instanceof Uint8Array) return value;
  return new Uint8Array(value);
}

async function digestOf(bytes) {
  const hash = await globalThis.crypto.subtle.digest('SHA-256', bytes);
  return Array.from(new Uint8Array(hash)).map(b => b.toString(16).padStart(2, '0')).join('');
}

class FileTransferFixture {
  constructor(send, deliver, options = {}) {
    this.send = send;
    this.deliver = deliver;
    this.chunk = options.chunk || 65536;
    this.maxSize = options.maxSize || 64 * 1024 * 1024;
    this.exists = options.exists || (() => false);
    this.reset();
  }

  reset() {
    this.local = null;
    this.remote = null;
    this.inbound = null;
    this.pending = null;
    this.outbound = null;
    this.pumping = false;
  }

  packet(type, ...args) {
    this.send(FILE + JSON.stringify([type, ...args]));
  }

  enable(on) {
    if (Boolean(this.local) === Boolean(on)) return;
    this.local = on ? globalThis.crypto.randomUUID() : null;
    this.inbound = null;
    this.pending = null;
    this.outbound = null;
    this.packet('opt-in', this.local);
  }

  ready() {
    return Boolean(this.local && this.remote);
  }

  /** Offer bytes for transfer. Returns the transfer id, or null when not allowed. */
  async offer(name, value) {
    if (!this.ready() || !validName(name)) return null;
    const bytes = toBytes(value);
    if (bytes.length > this.maxSize) return null;
    const id = globalThis.crypto.randomUUID();
    this.pending = {id, name, bytes, offset: 0, accepted: false};
    this.packet('offer', this.local, this.remote, id, name, bytes.length, await digestOf(bytes));
    return id;
  }

  async finishInbound() {
    const state = this.inbound;
    this.inbound = null;
    if (state.received !== state.size) {
      this.packet('corrupt', state.id, 'size');
      this.deliver({type: 'corrupt', id: state.id, name: state.name});
      return;
    }
    const digest = await digestOf(state.parts);
    if (digest !== state.digest) {
      this.packet('corrupt', state.id, 'digest');
      this.deliver({type: 'corrupt', id: state.id, name: state.name});
      return;
    }
    this.packet('complete', state.id);
    this.deliver({type: 'complete', id: state.id, name: state.name, bytes: state.parts});
  }

  cancel(id) {
    const had = (this.inbound && this.inbound.id === id) || (this.pending && this.pending.id === id) ||
      (this.outbound && this.outbound.id === id);
    this.inbound = null;
    this.pending = null;
    this.outbound = null;
    if (had) this.packet('cancel', id);
    this.deliver({type: 'cancelled', id});
    return had;
  }

  pump() {
    const state = this.pending;
    if (!state || !state.accepted || this.pumping) return;
    this.pumping = true;
    try {
      while (this.pending === state && state.offset < state.bytes.length) {
        const end = Math.min(state.bytes.length, state.offset + this.chunk);
        this.send(state.bytes.slice(state.offset, end));
        state.offset = end;
        this.deliver({type: 'progress', id: state.id, sent: state.offset, total: state.bytes.length});
      }
      if (this.pending === state) {
        this.packet('done', state.id);
        this.deliver({type: 'sent', id: state.id, name: state.name, size: state.bytes.length});
        this.outbound = {id: state.id, name: state.name, size: state.bytes.length};
        this.pending = null;
      }
    } finally {
      this.pumping = false;
    }
  }

  receive(raw) {
    if (raw instanceof ArrayBuffer || ArrayBuffer.isView(raw)) {
      if (!this.inbound) return false;
      const chunk = toBytes(raw instanceof ArrayBuffer ? new Uint8Array(raw) : raw);
      const state = this.inbound;
      if (state.received + chunk.length > state.size) {
        this.inbound = null;
        this.packet('corrupt', state.id, 'overflow');
        this.deliver({type: 'corrupt', id: state.id, name: state.name});
        return false;
      }
      state.chunks.push(chunk);
      state.received += chunk.length;
      this.deliver({type: 'progress', id: state.id, received: state.received, total: state.size});
      if (state.received === state.size) this.finishInbound();
      return true;
    }
    if (typeof raw !== 'string' || !raw.startsWith(FILE) || raw.length > 4096) return false;
    let p;
    try { p = JSON.parse(raw.slice(FILE.length)); } catch { return false; }
    if (!Array.isArray(p)) return false;
    const uuid = v => typeof v === 'string' && /^[a-f0-9-]{36}$/.test(v);
    if (p[0] === 'opt-in' && p.length === 2 && (p[1] === null || uuid(p[1]))) {
      if (this.remote !== p[1]) {
        this.remote = p[1];
        this.inbound = null;
        this.pending = null;
        this.outbound = null;
      }
      return true;
    }
    if (!this.ready()) return false;
    if (p[0] === 'offer' && p.length === 7 && p[1] === this.remote && p[2] === this.local &&
        uuid(p[3]) && validName(p[4]) && Number.isSafeInteger(p[5]) && p[5] >= 0 &&
        p[5] <= this.maxSize && HEX64.test(p[6])) {
      if (this.inbound || this.exists(p[4])) {
        this.packet('reject', p[3], this.exists(p[4]) ? 'conflict' : 'busy');
        return false;
      }
      this.inbound = {id: p[3], name: p[4], size: p[5], digest: p[6], received: 0, chunks: [], parts: null};
      Object.defineProperty(this.inbound, 'parts', {
        get() {
          const total = new Uint8Array(this.chunks.reduce((n, c) => n + c.length, 0));
          let at = 0;
          for (const c of this.chunks) { total.set(c, at); at += c.length; }
          return total;
        },
      });
      this.packet('accept', p[3]);
      this.deliver({type: 'accepted', id: p[3], name: p[4], size: p[5]});
      if (p[5] === 0) this.finishInbound();
      return true;
    }
    if (p[0] === 'accept' && p.length === 2 && this.pending && this.pending.id === p[1]) {
      this.pending.accepted = true;
      this.pump();
      return true;
    }
    if (p[0] === 'reject' && p.length === 3 && this.pending && this.pending.id === p[1]) {
      this.deliver({type: 'rejected', id: p[1], reason: p[2]});
      this.pending = null;
      return true;
    }
    if (p[0] === 'cancel' && p.length === 2) {
      const inbound = this.inbound;
      const pending = this.pending;
      const outbound = this.outbound;
      this.inbound = null;
      this.pending = null;
      this.outbound = null;
      if ((inbound && inbound.id === p[1]) || (pending && pending.id === p[1]) ||
          (outbound && outbound.id === p[1])) {
        this.deliver({type: 'cancelled', id: p[1], by: 'remote'});
      }
      return true;
    }
    if ((p[0] === 'complete' || p[0] === 'corrupt') && p.length >= 2 &&
        this.outbound && this.outbound.id === p[1]) {
      this.outbound = null;
      this.deliver({type: p[0] === 'complete' ? 'delivered' : 'failed', id: p[1]});
      return true;
    }
    return false;
  }
}

if (typeof module !== 'undefined') module.exports = {FileTransferFixture};
