package main

import (
	"net"
	"strconv"
	"testing"
	"time"
)

func TestParseAddrDualStack(t *testing.T) {
	good := []string{"127.0.0.1", "192.168.6.2", "::1", "240e:3a1:8880:4a40::2", "fd00::1"}
	for _, s := range good {
		if _, ok := parseAddr(s); !ok {
			t.Errorf("parseAddr rejected %q", s)
		}
	}
	bad := []string{"8.8.8.8", "0.0.0.0", "169.254.1.1", "fe80::1", "fe80::1%12", "::ffff:192.168.6.2", "ff02::1", "::"}
	for _, s := range bad {
		if _, ok := parseAddr(s); ok {
			t.Errorf("parseAddr accepted %q", s)
		}
	}
}

func TestBrokerDualStackListen(t *testing.T) {
	host := launch(t, buildBroker(t))
	id := testIdentity(t, "123456789", "dual test")
	cmd := host.startCommand(id)
	cmd["address6"] = "::1"
	host.send(cmd)
	ev := host.next("ready")
	port := int(ev["port"].(float64))
	if int(ev["port6"].(float64)) != port {
		t.Fatalf("expected port6 == port, got %v", ev)
	}
	for _, network := range []string{"tcp4", "tcp6"} {
		target := net.JoinHostPort("127.0.0.1", strconv.Itoa(port))
		if network == "tcp6" {
			target = net.JoinHostPort("::1", strconv.Itoa(port))
		}
		conn, err := net.DialTimeout(network, target, 2*time.Second)
		if err != nil {
			t.Fatalf("dial %s: %v", network, err)
		}
		conn.Close()
	}
}
