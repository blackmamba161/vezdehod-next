package nextlog

import (
	"crypto/aes"
	"crypto/cipher"
	"crypto/rand"
	"net/netip"
	"strings"
	"sync/atomic"

	"github.com/sagernet/sing-box/adapter"
	"github.com/sagernet/sing-box/common/process"
)

// DNS bootstrap is independent of route generations. Publish whole sets;
// never send the provider list to the journal or mutate a map after publication.
var providers atomic.Value

func SetProviders(names []string) bool {
	current := make(map[string]bool, len(names))
	for _, name := range names {
		if name == "" || len(name) > 253 || strings.Trim(name, "abcdefghijklmnopqrstuvwxyz0123456789-.") != "" {
			return false
		}
		if _, err := netip.ParseAddr(name); err == nil {
			return false
		}
		for _, label := range strings.Split(name, ".") {
			if label == "" || len(label) > 63 || label[0] == '-' || label[len(label)-1] == '-' {
				return false
			}
		}
		current[name] = true
	}
	providers.Store(current)
	return true
}

func ProviderName(host string) bool {
	current, _ := providers.Load().(map[string]bool)
	return current[strings.TrimSuffix(strings.ToLower(host), ".")]
}

// Only the ordered user suffix changes. Sniffing, DNS interception and
// protection stay ahead of it. One atomic publication for both matchers.
type Generation struct {
	Revision uint64
	Services map[int]string
	Rules    []adapter.Rule
	DNS      []adapter.DNSRule
	Targets  []string
	Default  string
}

var active atomic.Pointer[Generation]
var Prefix, DNSPrefix int
var BaseDNS []adapter.DNSRule

func Current() *Generation { return active.Load() }

// Keep replay inputs only while a socket is open. No plaintext destination
// history when logging is disabled. A new ephemeral key for each router.
var key = func() cipher.AEAD {
	var secret [32]byte
	rand.Read(secret[:])
	block, _ := aes.NewCipher(secret[:])
	aead, _ := cipher.NewGCMWithRandomNonce(block)
	return aead
}()

func seal(m *adapter.InboundContext) []byte {
	path := ""
	if m.ProcessInfo != nil {
		path = m.ProcessInfo.ProcessPath
	}
	data := strings.Join([]string{m.Destination.Addr.String(), path, m.Domain, m.NextECH}, "\x00")
	return key.Seal(nil, nil, []byte(data), nil)
}
func (g *Generation) changed(s *stream) bool {
	data, err := key.Open(nil, nil, s.sealed, nil)
	if err != nil {
		return true
	}
	fields := strings.Split(string(data), "\x00")
	if len(fields) != 4 {
		return true
	}
	var m adapter.InboundContext
	m.Destination.Addr, _ = netip.ParseAddr(fields[0])
	if fields[1] != "" {
		m.ProcessInfo = &process.Info{ProcessPath: fields[1]}
	}
	for i, tag := range g.Targets {
		rule := g.Rules[Prefix+i]
		m.Domain = fields[2]
		m.ResetRuleCache()
		if !rule.Match(&m) {
			if fields[3] == "" || tag == "direct" {
				continue
			}
			m.Domain = fields[3]
			m.ResetRuleCache()
			if !rule.Match(&m) {
				continue
			}
		}
		return s.target != tag
	}
	return s.target != g.Default
}
func Publish(g *Generation) {
	journal.Lock()
	active.Store(g)
	var closing []*stream
	for s := range open {
		if g.changed(s) {
			closing = append(closing, s)
		}
	}
	journal.Unlock()
	for _, s := range closing {
		_ = s.close()
	}
}
