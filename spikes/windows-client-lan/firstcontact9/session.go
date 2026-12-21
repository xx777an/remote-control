package firstcontact9

import (
	"bytes"
	"context"
	"crypto/ed25519"
	"crypto/hmac"
	"crypto/tls"
	"io"
	"net"
	"sync"
	"time"
)

// Session owns the live control TLS connection. Its peer is authenticated but
// is not a persistent trust record. Close revokes all associated channels.
// Drain control input continuously so transport loss is detected promptly;
// callers must maintain an application heartbeat for silent network loss.
type Session struct {
	wire        *stream
	code        string
	peer        Pin
	token       [32]byte
	key         ed25519.PrivateKey // present only on the initiating endpoint
	permissions uint64
	ctx         context.Context
	cancel      context.CancelFunc
	mu          sync.Mutex
	channels    map[byte]*Channel
}

// stream has one bounded receive buffer and monitors clean or abrupt EOF even
// if the application is momentarily not reading (until that buffer fills).
// A raw close wakes the TLS reader; closing the pipe wakes its blocked writer.
type stream struct {
	tls *tls.Conn
	raw net.Conn
	r   *io.PipeReader
	w   *io.PipeWriter

	once    sync.Once
	onClose func()
}

func newStream(c *tls.Conn, raw net.Conn, onClose func()) *stream {
	r, w := io.Pipe()
	return &stream{tls: c, raw: raw, r: r, w: w, onClose: onClose}
}
func (s *stream) start() {
	go func() {
		var buf [16 * 1024]byte
		for {
			n, e := s.tls.Read(buf[:])
			if n > 0 {
				if _, err := s.w.Write(buf[:n]); err != nil {
					break
				}
			}
			if e != nil {
				break
			}
		}
		s.close()
	}()
}
func (s *stream) Read(b []byte) (int, error) { return s.r.Read(b) }
func (s *stream) Write(b []byte) (int, error) {
	n, e := s.tls.Write(b)
	if e != nil {
		s.close()
	}
	return n, e
}
func (s *stream) close() {
	s.once.Do(func() {

		s.onClose()
		s.raw.Close()
		s.w.Close()
		s.r.Close()
	})
}

func newSession(c *tls.Conn, raw net.Conn, code string, peer Pin, token [32]byte, permissions uint64, key ed25519.PrivateKey) *Session {
	ctx, cancel := context.WithCancel(context.Background())
	s := &Session{code: code, peer: peer, token: token, key: bytes.Clone(key), permissions: permissions, ctx: ctx, cancel: cancel, channels: make(map[byte]*Channel)}
	s.wire = newStream(c, raw, s.revoke)
	s.wire.start()
	return s
}
func (s *Session) Peer() Pin                  { return s.peer }
func (s *Session) Done() <-chan struct{}      { return s.ctx.Done() }
func (s *Session) closed() bool               { return s.ctx.Err() != nil }
func (s *Session) Read(b []byte) (int, error) { return s.wire.Read(b) }
func (s *Session) Write(b []byte) (int, error) {
	if s.closed() {
		return 0, net.ErrClosed
	}
	return s.wire.Write(b)
}
func (s *Session) Close() error { s.wire.close(); return nil }
func (s *Session) revoke() {
	s.mu.Lock()
	s.cancel()
	clear(s.token[:])
	clear(s.key)
	active := make([]*Channel, 0, len(s.channels))
	for _, a := range s.channels {
		active = append(active, a)
	}
	s.mu.Unlock()
	for _, a := range active {
		a.Close()
	}
}

// Channel is a single permitted attachment on a fresh TLS connection. It is
// scoped to the control lease, channel ID, controller key and host pin.
type Channel struct {
	wire  *stream
	id    byte
	owner *Session
	done  chan struct{}
}

func (a *Channel) ID() byte              { return a.id }
func (a *Channel) Peer() Pin             { return a.owner.peer }
func (a *Channel) Done() <-chan struct{} { return a.done }
func (a *Channel) Read(b []byte) (int, error) {
	if a.owner.closed() {
		return 0, net.ErrClosed
	}
	return a.wire.Read(b)
}
func (a *Channel) Write(b []byte) (int, error) {
	if a.owner.closed() {
		return 0, net.ErrClosed
	}
	return a.wire.Write(b)
}
func (a *Channel) Close() error { a.wire.close(); return nil }

// install runs under the session mutex, in the same order as revocation. The
// host sends readiness before handing off the stream. Never hold this lock
// across an unbounded write (the socket still has its handshake deadline).
func (s *Session) install(c *tls.Conn, raw net.Conn, id byte, host bool, claim func() bool) (*Channel, error) {
	if s.closed() || s.channels[id] != nil {
		return nil, ErrDenied
	}
	if host {
		if e := send(c, []byte{'R'}); e != nil {
			return nil, e
		}
	}
	if e := raw.SetDeadline(time.Time{}); e != nil {
		return nil, e
	}
	if !claim() {
		return nil, ErrDenied
	}
	a := &Channel{id: id, owner: s, done: make(chan struct{})}
	a.wire = newStream(c, raw, func() {
		s.mu.Lock()
		if s.channels[id] == a {
			delete(s.channels, id)
		}
		s.mu.Unlock()
		close(a.done)
	})
	s.channels[id] = a
	a.wire.start()
	return a, nil
}

// Attach takes ownership of a fresh, unwrapped connection to the already
// admitted host. It is valid only on the initiating endpoint of a live lease.
func (s *Session) Attach(ctx context.Context, raw net.Conn, id byte) (a *Channel, err error) {
	if raw == nil {
		return nil, ErrConfig
	}
	s.mu.Lock()
	key := bytes.Clone(s.key)
	token := s.token
	closed := s.closed()
	s.mu.Unlock()
	defer clear(key)
	defer clear(token[:])
	if closed || len(key) == 0 || id >= 64 {
		raw.Close()
		return nil, ErrDenied
	}
	ctx, claim, cleanup := own(ctx, raw)
	defer func() {
		cleanup(err == nil)
		if err != nil {
			err = ErrDenied
		}
	}()
	stop := context.AfterFunc(s.ctx, func() { raw.Close() })
	defer stop()
	if e := raw.SetDeadline(time.Now().Add(introTimeout)); e != nil {
		return nil, e
	}
	var pin Pin
	c := tls.Client(raw, clientTLS(&s.peer, &pin))
	if e := c.HandshakeContext(ctx); e != nil {
		return nil, e
	}
	hdr := append([]byte{attachment}, s.code...)
	hdr = append(hdr, id)
	hdr = append(hdr, token[:]...)
	defer clear(hdr)
	b, e := bind(c, hdr, pin)
	if e != nil {
		return nil, e
	}
	defer clear(b)
	if e = send(c, hdr); e != nil {
		return nil, e
	}
	if e = writeProof(c, key, b); e != nil {
		return nil, e
	}
	if e = expect(c, 'R'); e != nil {
		return nil, e
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	if ctx.Err() != nil {
		return nil, ErrDenied
	}
	return s.install(c, raw, id, false, claim)
}
func (h *Host) acceptAttachment(ctx context.Context, c *tls.Conn, raw net.Conn, hdr []byte, claim func() bool) (*Channel, error) {
	part, e := readN(c, 33)
	if e != nil {
		return nil, e
	}
	defer clear(part)
	id := part[0]
	if id >= 64 {
		return nil, ErrDenied
	}
	hdr = append(hdr, part...)
	defer clear(hdr)
	b, e := bind(c, hdr, h.pin)
	if e != nil {
		return nil, e
	}
	defer clear(b)
	_, pin, e := readProof(c, b)
	if e != nil {
		return nil, e
	}
	h.mu.Lock()
	s := h.active
	closed := h.closed
	h.mu.Unlock()
	if closed || s == nil || s.permissions&(uint64(1)<<id) == 0 || !hmac.Equal(pin[:], s.peer[:]) {
		return nil, ErrDenied
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	if ctx.Err() != nil || s.closed() || !hmac.Equal(part[1:], s.token[:]) {
		return nil, ErrDenied
	}
	return s.install(c, raw, id, true, claim)
}
