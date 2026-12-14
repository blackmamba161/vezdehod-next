package nextlog

import (
	"net/netip"
	"path/filepath"
	"strings"
	"sync"
	"sync/atomic"
	"time"
	"unicode"

	"github.com/sagernet/sing-box/adapter"
	N "github.com/sagernet/sing/common/network"
)

// App summaries contain no destinations. Only an explicitly enabled journal
// retains endpoint information, and only for the last 128 decisions.
type Owner struct {
	Service string `json:"service,omitempty"`
	Process string `json:"process"`
	PID     uint32 `json:"pid"`
	Network string `json:"network"`
	Route   string `json:"route"`
}

type counters struct {
	up, down atomic.Int64
	active   int
}

type Usage struct {
	Owner
	Up     int64 `json:"up"`
	Down   int64 `json:"down"`
	Active int   `json:"active"`
}

type Decision struct {
	Usage
	ID      uint64 `json:"id"`
	Time    int64  `json:"time"`
	Domain  string `json:"domain"`
	Address string `json:"address"`
	Port    uint16 `json:"port"`
	Index   int    `json:"index"`
}

type record struct {
	Decision
	bytes *counters
}

var journal struct {
	sync.Mutex
	enabled      bool
	entries      [128]record
	sequence     uint64
	next, length int
}

var started = time.Now()
var services map[int]string
var meters = make(map[Owner]*counters)

func SetJournal(enabled bool) {
	journal.Lock()
	defer journal.Unlock()
	journal.enabled = enabled
	clear(journal.entries[:])
	journal.next, journal.length = 0, 0
}

func owner(m *adapter.InboundContext, index int, target string) Owner {
	if strings.HasPrefix(target, "server-") {
		target = "server"
	}
	key := Owner{Network: m.Network, Route: target, Service: services[index]}
	if info := m.ProcessInfo; info != nil {
		key.PID = info.ProcessID
		if info.ProcessPath != "" {
			key.Process = strings.Map(func(r rune) rune {
				if !unicode.IsPrint(r) {
					return -1
				}
				return r
			}, filepath.Base(info.ProcessPath))
		}
	}
	return key
}

func recordLocked(m *adapter.InboundContext, index int, key Owner, bytes *counters) {
	if !journal.enabled {
		return
	}
	domain := strings.TrimSuffix(strings.ToLower(m.Domain), ".")
	if len(domain) > 253 || strings.Trim(domain, "abcdefghijklmnopqrstuvwxyz0123456789-_.") != "" {
		domain = ""
	}
	if _, err := netip.ParseAddr(domain); err == nil {
		domain = ""
	}
	var address string
	if m.Destination.Addr.IsValid() {
		address = m.Destination.Addr.String()
	}
	journal.sequence++
	row := Decision{Usage: Usage{Owner: key}, ID: journal.sequence, Time: time.Now().Unix(), Domain: domain,
		Address: address, Port: m.Destination.Port, Index: index}
	journal.entries[journal.next] = record{row, bytes}
	journal.next = (journal.next + 1) % len(journal.entries)
	journal.length = min(journal.length+1, len(journal.entries))
}

// Route is called for rejected connections. They do not consume payload bytes.
func Route(m *adapter.InboundContext, index int, target string) {
	journal.Lock()
	defer journal.Unlock()
	recordLocked(m, index, owner(m, index, target), nil)
}

// Counters wrap the inbound connection after sniffed bytes have been put back.
// Reads are uploads from the app. Writes are downloads to the app.
func Track(m *adapter.InboundContext, index int, target string) ([]*atomic.Int64, []*atomic.Int64, N.CloseHandlerFunc) {
	key := owner(m, index, target)
	journal.Lock()
	defer journal.Unlock()
	bucket := key
	if len(meters) >= 1024 && meters[bucket] == nil {
		// Bound memory even on machines that constantly spawn new processes.
		bucket.Process, bucket.PID, bucket.Service = "", 0, ""
	}
	group := meters[bucket]
	if group == nil {
		group = new(counters)
		meters[bucket] = group
	}
	group.active++
	upload, download := []*atomic.Int64{&group.up}, []*atomic.Int64{&group.down}
	var flow *counters
	if journal.enabled {
		flow = &counters{active: 1}
		recordLocked(m, index, key, flow)
		upload = append(upload, &flow.up)
		download = append(download, &flow.down)
	}
	return upload, download, N.OnceClose(func(error) {
		journal.Lock()
		group.active--
		if flow != nil {
			flow.active = 0
		}
		journal.Unlock()
	})
}

func Decisions() []Decision {
	journal.Lock()
	defer journal.Unlock()
	result := make([]Decision, journal.length)
	for i := range result {
		r := journal.entries[(journal.next-1-i+len(journal.entries))%len(journal.entries)]
		result[i] = r.Decision
		if b := r.bytes; b != nil {
			result[i].Down, result[i].Up, result[i].Active = b.down.Load(), b.up.Load(), b.active
		}
	}
	return result
}

func Traffic() []Usage {
	journal.Lock()
	defer journal.Unlock()
	rows := make([]Usage, 0, len(meters))
	for key, b := range meters {
		rows = append(rows, Usage{key, b.up.Load(), b.down.Load(), b.active})
	}
	return rows
}

func SampleTime() float64 { return time.Since(started).Seconds() }
