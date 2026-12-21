package main

import (
	"bytes"
	"context"
	"encoding/base64"
	"io"
	"net"
	"net/netip"
	"strings"
	"time"
	"unicode"
	"unicode/utf8"

	fc "local/rtc-firstcontact9"
)

const (
	ioTimeout    = 5 * time.Second
	readyTimeout = 20 * time.Second
	pulseEvery   = 2 * time.Second
	pulseTimeout = 10 * time.Second
	maxName      = 96
)

type attempt struct {
	generation  uint64
	awaiting    string
	ctx         context.Context
	cancel      context.CancelFunc
	view        bool
	visible     bool
	appReady    bool
	ready       chan string
	readyBy     time.Time // set only after authenticated metadata is exchanged
	hostAck     chan struct{}
	prompt      *fc.Prompt
	promptID    uint64
	session     *fc.Session
	target      *net.TCPAddr
	attachments map[uint64]*attachment
}

func (b *broker) begin(view bool, generation uint64) *attempt {
	ctx, cancel := context.WithCancel(b.ctx)
	a := &attempt{generation: generation, ctx: ctx, cancel: cancel, view: view, visible: view, ready: make(chan string, 1), hostAck: make(chan struct{}), attachments: make(map[uint64]*attachment)}
	b.current = a
	return a
}

// finish runs under mu. Old workers may still be unwinding, but cannot publish
// anything for a retired attempt or leave an admitted socket reachable.
func (b *broker) finish(a *attempt, denied bool) {
	if b.current != a {
		return
	}
	b.current = nil
	a.cancel()
	if a.session != nil {
		a.session.Close()
	}
	for _, x := range a.attachments {
		x.close()
	}
	if a.visible && b.ctx.Err() == nil {
		if denied && a.view && !a.appReady {
			b.emit(event{Generation: a.generation, Event: "denied"})
		}
		b.emit(event{Generation: a.generation, Event: "closed"})
	}
}

func (b *broker) setPassword(c rpc) {
	reply := event{Event: "password_applied", ID: c.ID}
	encoded := c.Registration
	if encoded == "" {
		if b.host.SetPassword(nil) != nil {
			reply.Event = "password_failed"
		}
	} else {
		reply.Event = "password_failed"
		if len(encoded) <= base64.StdEncoding.EncodedLen(1024) {
			blob, err := base64.StdEncoding.Strict().DecodeString(encoded)
			defer clear(blob)
			if err == nil && base64.StdEncoding.EncodeToString(blob) == encoded {
				r, err := fc.ParseRegistration(blob)
				if err == nil && b.host.SetPassword(r) == nil {
					reply.Event, reply.Enabled = "password_applied", true
				}
			}
		}
		if !reply.Enabled {
			_ = b.host.SetPassword(nil)
		}
	}
	b.emit(reply)
}

func (b *broker) connect(c rpc) {
	if c.Generation <= b.outgoingGeneration || c.Generation > maxGeneration || c.Generation%2 != 0 {
		return
	}
	b.outgoingGeneration = c.Generation
	if b.current != nil || !b.reserveWorker() {
		b.emit(event{Event: "busy", Generation: c.Generation})
		b.emit(event{Event: "closed", Generation: c.Generation})
		return
	}
	a := b.begin(true, c.Generation)
	addr, ok := parseAddr(c.Address)
	cfg := fc.ClientConfig{Code: c.Code, Mode: fc.Approval}
	var pin fc.Pin
	if !ok || !portOK(c.Port, false) || !digits(c.Code, 9) ||
		(c.Password != "-" && !digits(c.Password, 6)) || (c.Pin != "" && (!decode32(c.Pin, pin[:]) || pin == (fc.Pin{}))) {
		<-b.workers
		b.finish(a, true)
		return
	}
	if c.Pin != "" {
		cfg.ExpectedHost = &pin
	}
	if c.Password != "-" {
		cfg.Mode, cfg.Password = fc.Password, []byte(c.Password)
	}
	cfg.Key = bytes.Clone(b.key)
	a.target = net.TCPAddrFromAddrPort(addrPort(addr, *c.Port))
	go func() {
		defer func() { <-b.workers }()
		defer b.retire(a)
		defer clear(cfg.Password)
		defer clear(cfg.Key)
		raw, err := b.dial(a.ctx, a.target)
		if err != nil {
			return
		}
		prompts := make(chan *fc.Prompt, 1)
		cfg.Prompts = prompts
		out := make(chan *fc.Session, 1)
		go func() { s, _ := fc.Connect(a.ctx, raw, cfg); out <- s }()
		s := b.admit(a, out, prompts)
		clear(cfg.Password)
		clear(cfg.Key)
		if s != nil {
			b.control(a, raw, s, c.Code)
		}
	}()
}

// Accept and Connect own their raw sockets from here. Always consume the
// final result, even after end; control closes any stale successful result.
func (b *broker) admit(a *attempt, out <-chan *fc.Session, prompts <-chan *fc.Prompt) *fc.Session {
	for {
		select {
		case s := <-out:
			return s
		case p := <-prompts:
			b.mu.Lock()
			if b.current != a || done(p.Done()) || a.promptID != 0 {
				p.Reject()
			} else {
				a.visible = true
				a.prompt, a.promptID = p, b.nextID()
				role := "host"
				if a.view {
					role = "view"
				}
				b.emit(event{Generation: a.generation, Event: "prompt", ID: a.promptID, Role: role, Comparison: p.Comparison()})
			}
			b.mu.Unlock()
		}
	}
}

func done(ch <-chan struct{}) bool {
	select {
	case <-ch:
		return true
	default:
		return false
	}
}

func (b *broker) retire(a *attempt) {
	b.mu.Lock()
	defer b.mu.Unlock()
	b.finish(a, true)
}

func (b *broker) listen(l *net.TCPListener) {
	for {
		raw, err := l.AcceptTCP()
		if err != nil {
			b.cancel()
			return
		}
		if _, ok := parseAddr(raw.RemoteAddr().(*net.TCPAddr).AddrPort().Addr().Unmap().String()); !ok {
			raw.Close()
			continue
		}
		b.mu.Lock()
		a := b.current
		intro := a == nil
		// Prompt routing is unambiguous: only one incoming control handshake
		// while idle, then concurrent attachment handshakes on a ready lease.
		allowed := (intro && b.inbound == 0 && b.incomingGeneration < maxGeneration) || (!intro && !a.view && a.appReady)
		if b.ctx.Err() != nil || !allowed || !b.reserveWorker() {
			b.mu.Unlock()
			raw.Close()
			continue
		}
		b.inbound++
		if intro {
			// Old, cancelled attachment handshakes cannot publish into this intro.
			for len(b.prompts) != 0 {
				(<-b.prompts).Reject()
			}
			if b.incomingGeneration == 0 {
				b.incomingGeneration = 1
			} else {
				b.incomingGeneration += 2
			}
			a = b.begin(false, b.incomingGeneration)
		}
		b.mu.Unlock()
		go b.accept(a, raw, intro)
	}
}

func (b *broker) accept(a *attempt, raw *net.TCPConn, intro bool) {
	defer func() { <-b.workers }()
	if !intro {
		s, ch, _ := b.host.Accept(a.ctx, raw)
		if ch != nil {
			select {
			case <-a.hostAck:
			case <-a.ctx.Done():
				ch.Close()
				ch = nil
			}
		}
		b.mu.Lock()
		defer b.mu.Unlock()
		b.inbound--
		if s != nil {
			s.Close()
		}
		if ch != nil {
			b.offer(a, ch)
		}
		return
	}
	out := make(chan *fc.Session, 1)
	go func() {
		s, ch, _ := b.host.Accept(a.ctx, raw)
		if ch != nil {
			ch.Close()
		}
		out <- s
	}()
	s := b.admit(a, out, b.prompts)
	b.mu.Lock()
	b.inbound--
	b.mu.Unlock()
	defer b.retire(a)
	if s != nil {
		b.control(a, raw, s, "")
	}
}

func (b *broker) dial(ctx context.Context, target *net.TCPAddr) (net.Conn, error) {
	ta := target.AddrPort()
	d := net.Dialer{Timeout: ioTimeout}
	local := b.addr
	if ta.Addr().Is6() {
		local = b.addr6
	}
	if local.IsValid() && local.Is4() == ta.Addr().Is4() {
		d.LocalAddr = net.TCPAddrFromAddrPort(addrPort(local, 0))
	}
	return d.DialContext(ctx, "tcp", target.String())
}

func addrPort(ip netip.Addr, port int) netip.AddrPort {
	return netip.AddrPortFrom(ip, uint16(port))
}

func validName(s string) bool {
	if len(s) > maxName || !utf8.ValidString(s) || strings.TrimSpace(s) == "" {
		return false
	}
	for _, r := range s {
		if unicode.Is(unicode.C, r) || r == '\u2028' || r == '\u2029' {
			return false
		}
	}
	return true
}

func write(w io.Writer, b []byte) error {
	n, err := w.Write(b)
	if err == nil && n != len(b) {
		return io.ErrShortWrite
	}
	return err
}

func (b *broker) exchange(s *fc.Session) (code, name string, ok bool) {
	// This application preface is carried inside the admitted TLS stream,
	// never on the LAN discovery socket. Codes are locators, not identities.
	hdr := []byte("R9B2" + b.code)
	if write(s, append(append(hdr, byte(len(b.name))), b.name...)) != nil {
		return
	}
	if _, err := io.ReadFull(s, hdr); err != nil || string(hdr[:4]) != "R9B2" {
		return
	}
	code = string(hdr[4:])
	var size [1]byte
	if !digits(code, 9) {
		return
	}
	if _, err := io.ReadFull(s, size[:]); err != nil || size[0] == 0 || size[0] > maxName {
		return
	}
	raw := make([]byte, size[0])
	if _, err := io.ReadFull(s, raw); err != nil {
		return
	}
	name = string(raw)
	return code, name, validName(name)
}

func (b *broker) control(a *attempt, raw net.Conn, s *fc.Session, expectedCode string) {
	defer s.Close()
	b.mu.Lock()
	if b.current != a {
		b.mu.Unlock()
		return
	}
	a.session = s // end / EOF can now interrupt even the metadata exchange
	a.prompt = nil
	b.mu.Unlock()
	if raw.SetDeadline(time.Now().Add(ioTimeout)) != nil {
		return
	}
	code, name, ok := b.exchange(s)
	if !ok || (a.view && code != expectedCode) {
		return
	}
	if raw.SetReadDeadline(time.Now().Add(pulseTimeout)) != nil {
		return
	}
	e := event{Generation: a.generation, Code: code, Name: name, Pin: pinText(s.Peer())}
	readyBy := time.Now().Add(readyTimeout)
	transition := func(kind, awaiting string, active bool) bool {
		b.mu.Lock()
		defer b.mu.Unlock()
		if b.current != a || a.ctx.Err() != nil || done(s.Done()) || !time.Now().Before(readyBy) {
			return false
		}
		a.visible, a.readyBy, a.awaiting, a.appReady = true, readyBy, awaiting, active
		if kind != "" {
			e.Event = kind
			b.emit(e)
		}
		return true
	}
	if !a.view && !transition("host_pending", "host_ready", false) {
		return
	}
	// Only these one-byte control frames are allowed after metadata. Reading
	// continuously also drains the primitive's bounded TLS receive buffer.
	frames := make(chan byte)
	go func() {
		defer close(frames)
		var data [1]byte
		for {
			if _, err := io.ReadFull(s, data[:]); err != nil {
				return
			}
			select {
			case frames <- data[0]:
			case <-a.ctx.Done():
				return
			case <-s.Done():
				return
			}
		}
	}()
	pulse := time.NewTicker(pulseEvery)
	defer pulse.Stop()
	limit := time.NewTimer(time.Until(readyBy))
	defer limit.Stop()
	waiting := limit.C
	send := func(msg byte) bool {
		return raw.SetWriteDeadline(time.Now().Add(ioTimeout)) == nil && write(s, []byte{msg}) == nil
	}
	prepared, peerPrepared, committed := false, false, false
	for {
		select {
		case <-a.ctx.Done():
			return
		case <-s.Done():
			return
		case <-waiting:
			return
		case <-pulse.C:
			if !send('H') {
				return
			}
		case op := <-a.ready:
			if !time.Now().Before(readyBy) || a.ctx.Err() != nil || done(s.Done()) {
				return
			}
			switch op {
			case "host_ready":
				prepared = true
				if !send('P') {
					return
				}
			case "view_ready":
				prepared = true
				if !send('V') {
					return
				}
			case "activate":
				if !a.view {
					// Handshakes racing F cannot publish an offer before host.
					if !transition("", "", true) || !send('F') || !transition("host", "", true) {
						return
					}
					close(a.hostAck)
					waiting = nil
				} else {
					committed = true
					if !send('A') {
						return
					}
				}
			}
		case msg, ok := <-frames:
			if !ok {
				return
			}
			switch {
			case msg == 'H':
			case msg == 'P' && a.view && !peerPrepared:
				peerPrepared = true
				if !transition("view_pending", "view_ready", false) {
					return
				}
			case msg == 'V' && !a.view && prepared && !peerPrepared:
				peerPrepared = true
				if !send('R') {
					return
				}
			case msg == 'A' && !a.view && peerPrepared && !committed:
				committed = true
				if !transition("host_commit", "activate", false) {
					return
				}
			case msg == 'R' && a.view && prepared && peerPrepared && waiting != nil:
				prepared = false // consume R only once
				if !transition("view_commit", "activate", false) {
					return
				}
			case msg == 'F' && a.view && committed && waiting != nil:
				if !transition("view", "", true) {
					return
				}
				waiting = nil
			default:
				return
			}
			if raw.SetReadDeadline(time.Now().Add(pulseTimeout)) != nil {
				return
			}
		}
	}
}
