package main

import (
	"context"
	"crypto/subtle"
	"io"
	"net"
	"strconv"
	"time"

	fc "local/rtc-firstcontact9"
)

const offerTimeout = 5 * time.Second

func slots(typ int) (first, n byte) {
	switch typ {
	case 0, 1, 2:
		return byte(typ * 8), 8
	case 3, 4, 5:
		return byte(typ + 21), 1
	default:
		return 0, 0
	}
}

func channelType(slot byte) (int, bool) {
	if slot < 24 {
		return int(slot / 8), true
	}
	return int(slot) - 21, slot <= 26
}

type rendezvous struct {
	port int
	a, b [32]byte
}

func endpoint(c rpc) (rendezvous, bool) {
	var r rendezvous
	var zero [32]byte
	if !portOK(c.Port, false) || !decode32(c.A, r.a[:]) || !decode32(c.B, r.b[:]) || r.a == r.b || r.a == zero || r.b == zero {
		return rendezvous{}, false
	}
	r.port = *c.Port
	return r, true
}

type attachment struct {
	ctx      context.Context
	cancel   context.CancelFunc
	id       uint64
	slot     byte
	stream   *fc.Channel
	local    net.Conn
	decision chan rendezvous // a host offer consumes at most one bridge instruction
}

func (x *attachment) close() {
	x.cancel()
	if x.stream != nil {
		x.stream.Close()
	}
	if x.local != nil {
		x.local.Close()
	}
}

func (a *attempt) newAttachment(id uint64, slot byte, stream *fc.Channel) *attachment {
	ctx, cancel := context.WithCancel(a.ctx)
	x := &attachment{id: id, slot: slot, stream: stream, ctx: ctx, cancel: cancel}
	a.attachments[id] = x
	return x
}

func (b *broker) attachmentCommand(c rpc) {
	a := b.current
	if c.ID == 0 || a == nil || a.generation != c.Generation {
		return
	}
	if c.Op != "attach" {
		if a.view {
			return
		}
		x := a.attachments[c.ID]
		if x == nil || x.decision == nil {
			return
		}
		r, ok := endpoint(c)
		if c.Op == "refuse" || !ok {
			x.close()
		} else {
			x.decision <- r
		}
		x.decision = nil
		return
	}
	if a.view && a.attachments[c.ID] != nil {
		return
	} // never disrupt a live ID
	fail := func() { b.emit(event{Event: "attach_failed", Generation: a.generation, ID: c.ID}) }
	if !a.view || !a.appReady || c.Type == nil {
		fail()
		return
	}
	r, ok := endpoint(c)
	first, n := slots(*c.Type)
	if !ok || n == 0 {
		fail()
		return
	}
	var occupied uint64
	for _, x := range a.attachments {
		occupied |= uint64(1) << x.slot
	}
	var slot byte
	for slot = first; slot < first+n; slot++ {
		if occupied&(uint64(1)<<slot) == 0 {
			break
		}
	}
	if slot == first+n || !b.reserveWorker() {
		fail()
		return
	}
	x := a.newAttachment(c.ID, slot, nil)
	go b.attach(a, x, r)
}

func (b *broker) attach(a *attempt, x *attachment, r rendezvous) {
	ctx, cancel := context.WithTimeout(x.ctx, ioTimeout)
	defer cancel()
	raw, err := b.dial(ctx, a.target)
	var stream *fc.Channel
	if err == nil {
		stream, _ = a.session.Attach(ctx, raw, x.slot)
	}
	<-b.workers // limits the dial/handshake, not the lifetime of the relay
	if stream == nil {
		b.finishAttachment(a, x, true)
		return
	}
	b.mu.Lock()
	if b.current != a || x.ctx.Err() != nil {
		b.mu.Unlock()
		stream.Close()
		return
	}
	x.stream = stream
	b.mu.Unlock()
	b.bridge(a, x, r)
}

func (b *broker) offer(a *attempt, stream *fc.Channel) {
	typ, ok := channelType(stream.ID())
	if !ok || b.current != a || a.ctx.Err() != nil || !a.appReady || done(stream.Done()) {
		stream.Close()
		return
	}
	x := a.newAttachment(b.nextID(), stream.ID(), stream)
	decision := make(chan rendezvous, 1)
	x.decision = decision
	b.emit(event{Event: "offer", Generation: a.generation, ID: x.id, Type: &typ})
	go func() {
		deadline := time.NewTimer(offerTimeout)
		defer deadline.Stop()
		select {
		case r := <-decision:
			b.bridge(a, x, r)
		case <-deadline.C:
			b.finishAttachment(a, x, true)
		case <-x.ctx.Done():
			b.finishAttachment(a, x, true)
		case <-stream.Done():
			b.finishAttachment(a, x, true)
		}
	}()
}

func (b *broker) finishAttachment(a *attempt, x *attachment, failed bool) {
	b.mu.Lock()
	defer b.mu.Unlock()
	if b.current != a || a.attachments[x.id] != x {
		return
	}
	x.close()
	delete(a.attachments, x.id)
	if failed && b.ctx.Err() == nil {
		b.emit(event{Event: "attach_failed", Generation: a.generation, ID: x.id})
	}
}

func (b *broker) bridge(a *attempt, x *attachment, r rendezvous) {
	failed := true
	defer func() { b.finishAttachment(a, x, failed) }()
	stream := x.stream
	// Stop an incomplete local dial/handshake and either copy direction when
	// the TLS attachment goes away, even if the local peer stops consuming.
	go func() {
		select {
		case <-x.ctx.Done():
		case <-stream.Done():
			x.cancel()
		}
	}()
	ctx, cancel := context.WithTimeout(x.ctx, ioTimeout)
	defer cancel()
	local, err := (&net.Dialer{}).DialContext(ctx, "tcp4", net.JoinHostPort("127.0.0.1", strconv.Itoa(r.port)))
	if err != nil {
		return
	}
	defer local.Close()
	b.mu.Lock()
	if b.current != a || x.ctx.Err() != nil {
		b.mu.Unlock()
		return
	}
	x.local = local
	b.mu.Unlock()
	stop := context.AfterFunc(x.ctx, func() { local.Close() })
	defer stop()
	until, _ := ctx.Deadline()
	if local.SetDeadline(until) != nil || write(local, r.a[:]) != nil {
		return
	}
	clear(r.a[:])
	var proof [32]byte
	_, err = io.ReadFull(local, proof[:])
	match := subtle.ConstantTimeCompare(proof[:], r.b[:]) == 1
	clear(proof[:])
	clear(r.b[:])
	if err != nil || !match || ctx.Err() != nil || local.SetDeadline(time.Time{}) != nil {
		return
	}
	failed = false
	cancel() // only the rendezvous is timed; the relay lives with the lease
	done := make(chan struct{})
	go func() {
		defer close(done)
		_, _ = io.Copy(stream, local)
		stream.Close()
		local.Close()
	}()
	_, _ = io.Copy(local, stream)
	stream.Close()
	local.Close()
	<-done
}
