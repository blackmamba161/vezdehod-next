// Package nextlog keeps opt-in filter and route events in the router's memory only.
package nextlog

import (
	"encoding/json"
	"net/netip"
	"path/filepath"
	"strings"
	"sync"
	"time"

	"github.com/sagernet/sing-box/adapter"
)

const capacity = 64

type config struct {
	Route   []int `json:"route"`
	DNS     []int `json:"dns"`
	Enabled bool  `json:"enabled"`
}

type Event struct {
	Time   int64  `json:"time"`
	Domain string `json:"domain"`
	Kind   string `json:"kind"`
}

var state struct {
	sync.Mutex
	route, dns   map[int]bool
	enabled      bool
	events       [capacity]Event
	next, length int
}

func Configure(value string) error {
	var options config
	if value != "" {
		if err := json.Unmarshal([]byte(value), &options); err != nil {
			return err
		}
	}
	state.Lock()
	defer state.Unlock()
	state.route, state.dns = indices(options.Route), indices(options.DNS)
	state.enabled = options.Enabled
	return nil
}

func indices(values []int) map[int]bool {
	result := make(map[int]bool, len(values))
	for _, value := range values {
		result[value] = true
	}
	return result
}

func Enable(enabled bool) {
	state.Lock()
	defer state.Unlock()
	state.enabled = enabled
	if !enabled {
		clear(state.events[:])
		state.next, state.length = 0, 0
	}
}

func Block(index int, domain, kind string) {
	state.Lock()
	defer state.Unlock()
	if !state.enabled || (kind == "dns" && !state.dns[index]) || (kind == "route" && !state.route[index]) {
		return
	}
	domain = strings.ToLower(strings.TrimSuffix(domain, "."))
	if len(domain) == 0 || len(domain) > 253 {
		return
	}
	if _, err := netip.ParseAddr(domain); err == nil {
		return
	}
	for _, c := range domain {
		if (c < 'a' || c > 'z') && (c < '0' || c > '9') && c != '.' && c != '-' && c != '_' {
			return // No destination IPs, control characters, URLs or other raw data.
		}
	}
	state.events[state.next] = Event{Time: time.Now().Unix(), Domain: domain, Kind: kind}
	state.next = (state.next + 1) % capacity
	state.length = min(state.length+1, capacity)
}

func Snapshot() []Event {
	state.Lock()
	defer state.Unlock()
	result := make([]Event, state.length)
	for i := range result {
		result[i] = state.events[(state.next-1-i+capacity)%capacity]
	}
	return result
}

type Decision struct {
	Time    int64  `json:"time"`
	Process string `json:"process"`
	Domain  string `json:"domain"`
	Network string `json:"network"`
	Route   string `json:"route"`
	Index   int    `json:"index"`
}

var journal struct {
	sync.Mutex
	enabled      bool
	entries      [128]Decision
	next, length int
}

func SetJournal(enabled bool) {
	journal.Lock()
	defer journal.Unlock()
	journal.enabled = enabled
	clear(journal.entries[:])
	journal.next, journal.length = 0, 0
}

func Route(metadata *adapter.InboundContext, index int, target string) {
	journal.Lock()
	defer journal.Unlock()
	if !journal.enabled {
		return
	}
	name := ""
	if info := metadata.ProcessInfo; info != nil && info.ProcessPath != "" {
		name = filepath.Base(info.ProcessPath)
	}
	domain := strings.TrimSuffix(strings.ToLower(metadata.Domain), ".")
	if len(domain) > 253 || strings.Trim(domain, "abcdefghijklmnopqrstuvwxyz0123456789-_.") != "" {
		domain = ""
	}
	if _, err := netip.ParseAddr(domain); err == nil {
		domain = ""
	}
	if strings.HasPrefix(target, "server-") {
		target = "server"
	}
	journal.entries[journal.next] = Decision{time.Now().Unix(), name, domain, metadata.Network, target, index}
	journal.next = (journal.next + 1) % len(journal.entries)
	journal.length = min(journal.length+1, len(journal.entries))
}

func Decisions() []Decision {
	journal.Lock()
	defer journal.Unlock()
	result := make([]Decision, journal.length)
	for i := range result {
		result[i] = journal.entries[(journal.next-1-i+len(journal.entries))%len(journal.entries)]
	}
	return result
}
