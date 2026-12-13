//go:build linux && !android

package net

import (
	"net"
	"os"
	"path/filepath"
	"testing"
)

func TestNextSocketOwner(t *testing.T) {
	l, err := net.Listen("tcp4", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	defer l.Close()
	for i := 0; i < 3; i++ {
		c, err := net.Dial("tcp4", l.Addr().String())
		if err != nil {
			t.Fatal(err)
		}
		defer c.Close()
		addr := c.LocalAddr().(*net.TCPAddr)
		for _, allow := range []bool{true, false} {
			pid, _, _, err := FindMatchingProcess("tcp", addr.IP.String(), uint16(addr.Port), "", 0, func(p int, n, exe string) bool { return allow && p == os.Getpid() })
			if err != nil || allow != (pid == os.Getpid()) {
				t.Fatalf("allow=%v pid=%d err=%v", allow, pid, err)
			}
		}
	}
}
func TestNextV4Mapped(t *testing.T) {
	d := t.TempDir()
	a, b := filepath.Join(d, "tcp"), filepath.Join(d, "tcp6")
	os.WriteFile(a, []byte("1: 0100007F:0123 a b c d e f g 0\n"), 0600)
	os.WriteFile(b, []byte("2: 0000000000000000FFFF00000100007F:0123 a b c d e f g 42\n"), 0600)
	inode, err := findInodeInFiles([]string{a, b}, "0100007F:0123", "")
	if inode != "42" || err != nil {
		t.Fatalf("inode=%q error=%v", inode, err)
	}
}
