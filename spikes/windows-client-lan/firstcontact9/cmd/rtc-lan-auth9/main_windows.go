// rtc-lan-auth9 is the Windows child process that owns the admitted LAN sockets.
package main

import (
	"bufio"
	"context"
	"crypto/ed25519"
	"crypto/tls"
	"encoding/hex"
	"encoding/json"
	"net"
	"net/netip"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"time"
	"unicode/utf8"

	"golang.org/x/sys/windows"
	fc "local/rtc-firstcontact9"
)

const maxRPC = 16 * 1024

type rpc struct {
	Op, Address, Address6, Code, Cert, Key, Budget, Name, Password, Pin string
	Registration, Comparison, A, B                                      string
	Port, Type                                                          *int
	ID                                                                  uint64
	Generation                                                          uint64
	Channels                                                            []int
}

type event struct {
	Event        string `json:"event"`
	Generation   uint64 `json:"generation,omitempty"`
	Enabled      bool   `json:"enabled,omitempty"`
	Op           string `json:"op,omitempty"`
	ID           uint64 `json:"id,omitempty"`
	Type         *int   `json:"type,omitempty"`
	Port         int    `json:"port,omitempty"`
	Port6        int    `json:"port6,omitempty"`
	Pin          string `json:"pin,omitempty"`
	Code         string `json:"code,omitempty"`
	Name         string `json:"name,omitempty"`
	Role         string `json:"role,omitempty"`
	Comparison   string `json:"comparison,omitempty"`
	Registration []byte `json:"registration,omitempty"`
}

func main() {
	if len(os.Args) != 1 || !isPipe(os.Stdin) || !isPipe(os.Stdout) {
		os.Exit(2)
	}
	run()
}

func isPipe(f *os.File) bool {
	ft, err := windows.GetFileType(windows.Handle(f.Fd()))
	return err == nil && ft == windows.FILE_TYPE_PIPE
}

func run() {
	ctx, cancel := context.WithCancel(context.Background())
	b := &broker{ctx: ctx, cancel: cancel, events: make(chan event, 64), workers: make(chan struct{}, 16)}
	defer b.shutdown()
	go func() {
		enc := json.NewEncoder(os.Stdout)
		for {
			select {
			case <-ctx.Done():
				return
			case e := <-b.events:
				if enc.Encode(e) != nil {
					cancel()
					return
				}
				clear(e.Registration)
			}
		}
	}()
	commands := make(chan rpc)
	go func() {
		defer close(commands)
		scan := bufio.NewScanner(os.Stdin)
		scan.Buffer(make([]byte, maxRPC), maxRPC)
		for scan.Scan() {
			line := scan.Bytes()
			var c rpc
			valid := utf8.Valid(line) && json.Unmarshal(line, &c) == nil
			clear(line)
			if !valid || c.Op == "" {
				cancel()
				return
			}
			select {
			case commands <- c:
			case <-ctx.Done():
				return
			}
		}
	}()
	for {
		select {
		case <-ctx.Done():
			return
		case c, ok := <-commands:
			if !ok || c.Op == "quit" {
				return
			}
			b.command(c)
		}
	}
}

type broker struct {
	ctx     context.Context
	cancel  context.CancelFunc
	events  chan event
	workers chan struct{}

	mu                                     sync.Mutex // owns current attempt, prompt/bridge IDs and event ordering
	host                                   *fc.Host
	listener                               *net.TCPListener
	listener6                              *net.TCPListener
	prompts                                chan *fc.Prompt
	key                                    ed25519.PrivateKey
	addr                                   netip.Addr
	addr6                                  netip.Addr
	code, name                             string
	serial                                 uint64
	incomingGeneration, outgoingGeneration uint64
	current                                *attempt
	inbound                                int // idle auth starts only after older inbound workers leave Accept
}

func (b *broker) emit(e event) {
	select {
	case b.events <- e:
	default:
		b.cancel() // missing a state transition is not recoverable
	}
}

func (b *broker) nextID() uint64 { b.serial++; return b.serial }

const maxGeneration = 2147483647

func (b *broker) command(c rpc) {
	b.mu.Lock()
	defer b.mu.Unlock()
	if b.ctx.Err() != nil {
		return
	}
	switch c.Op {
	case "start":
		if !b.start(c) {
			b.emit(event{Event: "error", Op: "start"})
		}
		return
	case "end":
		if b.current != nil && b.current.generation == c.Generation {
			b.finish(b.current, false)
		}
		return
	}
	if b.host == nil {
		b.emit(event{Event: "error", Op: "start"})
		return
	}
	switch c.Op {
	case "register":
		pwd := []byte(c.Password)
		defer clear(pwd)
		if c.ID != 0 {
			if r, err := fc.Register(b.code, b.host.Pin(), pwd); err == nil {
				if blob, err := r.MarshalBinary(); err == nil {
					b.emit(event{Event: "registration", ID: c.ID, Registration: blob})
					return
				}
			}
		}
		b.emit(event{Event: "error", Op: "register", ID: c.ID})
	case "password":
		b.setPassword(c)
	case "connect":
		b.connect(c)
	case "confirm", "reject":
		a := b.current
		if a == nil || a.generation != c.Generation || a.prompt == nil || a.promptID != c.ID {
			return
		}
		if c.Op == "confirm" && len(c.Comparison) == 26 {
			a.prompt.Confirm(c.Comparison)
		} else {
			a.prompt.Reject()
		}
		a.prompt = nil
	case "host_ready", "view_ready", "activate":
		if a := b.current; a != nil && a.generation == c.Generation && a.awaiting == c.Op &&
			time.Now().Before(a.readyBy) && !done(a.session.Done()) {
			a.awaiting = ""
			a.ready <- c.Op
		}
	case "attach", "bridge", "refuse":
		b.attachmentCommand(c)
	default:
		b.emit(event{Event: "error"})
	}
}

// parseAddr accepts the explicit loopback/private IPv4 addresses this broker
// has always used, plus unzoned IPv6 loopback, ULA and global unicast
// addresses for the dual-stack path. Link-local, multicast, unspecified and
// IPv4-mapped IPv6 literals stay rejected.
func parseAddr(s string) (netip.Addr, bool) {
	a, err := netip.ParseAddr(s)
	if err != nil || a.Zone() != "" || a.Is4In6() {
		return a, false
	}
	a = a.Unmap()
	if a.Is4() {
		return a, a.IsLoopback() || a.IsPrivate()
	}
	if a.IsLoopback() {
		return a, true
	}
	return a, a.IsGlobalUnicast() && !a.IsLinkLocalUnicast() && !a.IsMulticast() && !a.IsUnspecified()
}

func portOK(p *int, zero bool) bool { return p != nil && *p >= 0 && *p <= 65535 && (zero || *p != 0) }

func digits(s string, n int) bool {
	if len(s) != n {
		return false
	}
	for i := range len(s) {
		if s[i] < '0' || s[i] > '9' {
			return false
		}
	}
	return true
}

func decode32(s string, dst []byte) bool {
	if len(s) != 64 || strings.ToLower(s) != s {
		return false
	}
	_, err := hex.Decode(dst, []byte(s))
	return err == nil
}

func localPath(path string) bool {
	vol := filepath.VolumeName(path)
	if !filepath.IsAbs(path) || len(vol) != 2 || vol[1] != ':' {
		return false
	}
	root, err := windows.UTF16PtrFromString(vol + string(filepath.Separator))
	return err == nil && windows.GetDriveType(root) == windows.DRIVE_FIXED
}

func (b *broker) start(c rpc) bool {
	a, ok := parseAddr(c.Address)
	var a6 netip.Addr
	if c.Address6 != "" {
		var ok6 bool
		a6, ok6 = parseAddr(c.Address6)
		if !ok6 || !a6.Is6() {
			return false
		}
	}
	var expected fc.Pin
	if b.host != nil || !ok || !portOK(c.Port, true) || !digits(c.Code, 9) || !validName(c.Name) ||
		!decode32(c.Pin, expected[:]) || !localPath(c.Cert) || !localPath(c.Key) || !localPath(c.Budget) {
		return false
	}
	var permitted uint64
	for _, typ := range c.Channels {
		first, n := slots(typ)
		if n == 0 {
			return false
		}
		permitted |= ((uint64(1) << n) - 1) << first
	}
	cert, err := tls.LoadX509KeyPair(c.Cert, c.Key)
	if err != nil {
		return false
	}
	key, ok := cert.PrivateKey.(ed25519.PrivateKey)
	if !ok {
		return false
	}
	prompts := make(chan *fc.Prompt, cap(b.workers))
	host, err := fc.NewHost(fc.HostConfig{Code: c.Code, Certificate: cert, BudgetPath: c.Budget, Prompts: prompts, Channels: permitted})
	if err != nil {
		clear(key)
		return false
	}
	if host.Pin() != expected {
		host.Close()
		clear(key)
		return false
	}
	l, err := net.ListenTCP("tcp", net.TCPAddrFromAddrPort(netip.AddrPortFrom(a, uint16(*c.Port))))
	if err != nil {
		host.Close()
		clear(key)
		return false
	}
	port := l.Addr().(*net.TCPAddr).Port
	var l6 *net.TCPListener
	if a6.IsValid() {
		// Same port on the second family so one directory port covers both.
		// Best effort: a vanished IPv6 address leaves the IPv4 listener alone.
		if l6, err = net.ListenTCP("tcp", net.TCPAddrFromAddrPort(netip.AddrPortFrom(a6, uint16(port)))); err != nil {
			l6 = nil
		}
	}
	b.host, b.listener, b.listener6, b.prompts, b.key = host, l, l6, prompts, key
	b.addr, b.addr6, b.code, b.name = a, netip.Addr{}, c.Code, c.Name
	ready := event{Event: "ready", Port: port, Pin: pinText(host.Pin())}
	if l6 != nil {
		b.addr6 = a6
		ready.Port6 = port
	}
	b.emit(ready)
	go b.listen(l)
	if l6 != nil {
		go b.listen(l6)
	}
	return true
}

func pinText(pin fc.Pin) string { return hex.EncodeToString(pin[:]) }

func (b *broker) shutdown() {
	b.cancel()
	b.mu.Lock()
	defer b.mu.Unlock()
	if b.current != nil {
		b.finish(b.current, false)
	}
	if b.listener != nil {
		b.listener.Close()
		if b.listener6 != nil {
			b.listener6.Close()
		}
		b.host.Close()
		clear(b.key)
	}
}

func (b *broker) reserveWorker() bool {
	select {
	case b.workers <- struct{}{}:
		return true
	default:
		return false
	}
}
