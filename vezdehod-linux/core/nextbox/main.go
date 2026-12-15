// Linux TUN front end. Configuration and diagnostics use inherited pipes only.
package main

import (
	"bufio"
	"context"
	"errors"
	"fmt"
	"os"
	"strconv"
	"strings"
	"sync/atomic"
	"time"

	wire "github.com/miekg/dns"
	box "github.com/sagernet/sing-box"
	"github.com/sagernet/sing-box/adapter"
	"github.com/sagernet/sing-box/adapter/endpoint"
	"github.com/sagernet/sing-box/adapter/inbound"
	"github.com/sagernet/sing-box/adapter/outbound"
	services "github.com/sagernet/sing-box/adapter/service"
	"github.com/sagernet/sing-box/common/nextlog"
	"github.com/sagernet/sing-box/common/process"
	"github.com/sagernet/sing-box/dns"
	"github.com/sagernet/sing-box/dns/transport"
	"github.com/sagernet/sing-box/log"
	"github.com/sagernet/sing-box/option"
	"github.com/sagernet/sing-box/protocol/direct"
	"github.com/sagernet/sing-box/protocol/tun"
	"github.com/sagernet/sing-box/protocol/vless"
	"github.com/sagernet/sing-box/route"
	"github.com/sagernet/sing/common/json"
	"github.com/sagernet/sing/service"
)

type pairOptions struct {
	Servers []string `json:"servers"`
}
type pair struct {
	dns.TransportAdapter
	manager adapter.DNSTransportManager
}

var fallbacks atomic.Uint64

func newPair(ctx context.Context, _ log.ContextLogger, tag string, options pairOptions) (adapter.DNSTransport, error) {
	if len(options.Servers) != 2 {
		return nil, errors.New("DNS pair needs two transports")
	}
	return &pair{dns.NewTransportAdapter("next-pair", tag, options.Servers), service.FromContext[adapter.DNSTransportManager](ctx)}, nil
}
func (p *pair) Start(adapter.StartStage) error { return nil }
func (p *pair) Close() error                   { return nil }
func (p *pair) Exchange(ctx context.Context, query *wire.Msg) (*wire.Msg, error) {
	for i, tag := range p.Dependencies() {
		if ctx.Err() != nil {
			return nil, ctx.Err()
		}
		server, ok := p.manager.Transport(tag)
		if !ok {
			return nil, errors.New("missing DNS transport")
		}
		if i > 0 {
			fallbacks.Add(1)
		}
		attempt, cancel := context.WithTimeout(ctx, 2*time.Second)
		msg, err := server.Exchange(attempt, query.Copy())
		cancel()
		// An authoritative negative answer is not a transport failure.
		if err == nil && msg != nil && msg.Rcode != wire.RcodeServerFailure && msg.Rcode != wire.RcodeRefused {
			return msg, nil
		}
	}
	return nil, errors.New("both DNS transports failed")
}

func checkDNS(ctx context.Context, tag string) int64 {
	t, ok := service.FromContext[adapter.DNSTransportManager](ctx).Transport(tag)
	if !ok {
		return -1
	}
	probe, cancel := context.WithTimeout(ctx, 2400*time.Millisecond)
	defer cancel()
	start := time.Now()
	q := new(wire.Msg).SetQuestion("cp.cloudflare.com.", wire.TypeA)
	msg, err := t.Exchange(probe, q)
	if err != nil || msg == nil || msg.Rcode != wire.RcodeSuccess || len(msg.Answer) == 0 {
		return -1
	}
	return time.Since(start).Milliseconds()
}

// Polling the live view must not queue behind a slow DNS health check.
func monitor(ctx context.Context, file *os.File) {
	defer file.Close()
	input := bufio.NewScanner(file)
	input.Buffer(nil, 4<<20)
	for input.Scan() {
		command := input.Text()
		if value, ok := strings.CutPrefix(command, "providers "); ok {
			var names []string
			if json.Unmarshal([]byte(value), &names) == nil && names != nil && nextlog.SetProviders(names) {
				fmt.Fprintln(file, "ok")
			} else {
				fmt.Fprintln(file, "error")
			}
			continue
		}
		if value, ok := strings.CutPrefix(command, "policy "); ok {
			if err := updatePolicy(ctx, []byte(value)); err != nil {
				fmt.Fprintln(file, "error")
			} else {
				fmt.Fprintln(file, "ok")
			}
			continue
		}
		if command == "flush-dns" {
			service.FromContext[adapter.DNSRouter](ctx).ClearCache()
			fmt.Fprintln(file, "ok")
			continue
		}
		if value, ok := strings.CutPrefix(command, "manual "); ok {
			if nextlog.SetManual([]byte(value), false) == nil {
				fmt.Fprintln(file, "ok")
			} else {
				fmt.Fprintln(file, "error")
			}
			continue
		}
		reset := command == "clear-traffic"
		if !reset && command != "traffic" {
			return
		}
		data := map[string]any{"time": nextlog.SampleTime(), "usage": nextlog.Traffic(reset), "connections": []nextlog.Decision{}}
		if !reset {
			data["connections"] = nextlog.Decisions()
		}
		line, err := json.Marshal(data)
		if err != nil {
			return
		}
		if _, err = file.Write(append(line, '\n')); err != nil {
			return
		}
	}
}

func run() error {
	if err := nextlog.Configure(os.Getenv("VZ_FILTER_LOG")); err != nil {
		return err
	}
	ctx := service.ContextWithDefaultRegistry(context.Background())
	in := inbound.NewRegistry()
	tun.RegisterInbound(in)
	out := outbound.NewRegistry()
	direct.RegisterOutbound(out)
	vless.RegisterOutbound(out)
	resolvers := dns.NewTransportRegistry()
	transport.RegisterUDP(resolvers)
	transport.RegisterTCP(resolvers)
	transport.RegisterTLS(resolvers)
	transport.RegisterHTTPS(resolvers)
	dns.RegisterTransport[pairOptions](resolvers, "next-pair", newPair)
	ctx = box.Context(ctx, in, out, endpoint.NewRegistry(), resolvers, services.NewRegistry())
	input := bufio.NewReader(os.Stdin)
	data, err := input.ReadBytes('\n')
	if err != nil {
		return err
	}
	if strings.HasPrefix(string(data), "manual ") {
		if err = nextlog.SetManual(data[len("manual "):], true); err != nil {
			return err
		}
		data, err = input.ReadBytes('\n')
		if err != nil {
			return err
		}
	}
	options, err := json.UnmarshalExtendedContext[option.Options](ctx, data)
	if err != nil {
		return err
	}
	instance, err := box.New(box.Options{Options: options, Context: ctx})
	if err != nil {
		return err
	}
	defer instance.Close()
	if len(os.Args) == 2 && os.Args[1] == "check" {
		return nil
	}
	if err = instance.Start(); err != nil {
		return err
	}
	if fd, err := strconv.Atoi(os.Getenv("VZ_MONITOR_FD")); err == nil && fd >= 3 {
		go monitor(ctx, os.NewFile(uintptr(fd), "traffic"))
	}
	fmt.Println("ready")
	for {
		command, err := input.ReadString('\n')
		if err != nil {
			return nil
		}
		if command == "flush-dns\n" {
			service.FromContext[adapter.DNSRouter](ctx).ClearCache()
			fmt.Println("ok")
			continue
		}
		if command == "filter-log-on\n" || command == "filter-log-off\n" {
			nextlog.Enable(command == "filter-log-on\n")
			fmt.Println("ok")
			continue
		}
		if value, ok := strings.CutPrefix(command, "journal-ttl "); ok {
			seconds, err := strconv.ParseInt(strings.TrimSpace(value), 10, 32)
			if err != nil || seconds < 0 {
				fmt.Println("error")
				continue
			}
			nextlog.SetRetention(seconds)
			fmt.Println("ok")
			continue
		}
		if command == "journal-on\n" || command == "journal-off\n" {
			nextlog.SetJournal(command == "journal-on\n")
			fmt.Println("ok")
			continue
		}
		if command == "filter-events\n" || command == "journal\n" {
			var events any
			if command == "journal\n" {
				events = nextlog.Decisions()
			} else {
				events = nextlog.Snapshot()
			}
			line, err := json.Marshal(events)
			if err != nil {
				return err
			}
			fmt.Println(string(line))
			continue
		}
		stats := map[string]any{"lookups": process.Lookups.Load(), "misses": process.Misses.Load(), "rejects": route.Rejections.Load() + dns.Rejections.Load(), "direct": route.DirectCount.Load(), "vpn": route.VPNCount.Load(), "fallbacks": fallbacks.Load()}
		hits := make(map[int]uint64)
		for i := range route.RuleHits {
			if n := route.RuleHits[i].Load(); n != 0 {
				hits[i] = n
			}
		}
		stats["hits"] = hits
		if command == "dns\n" {
			tags := []string{"vpn-primary", "vpn-backup", "local-primary", "local-backup"}
			type result struct {
				tag string
				ms  int64
			}
			replies := make(chan result, len(tags))
			for _, tag := range tags {
				go func() { replies <- result{tag, checkDNS(ctx, tag)} }()
			}
			for range tags {
				reply := <-replies
				stats[reply.tag] = reply.ms
			}
		}
		line, err := json.Marshal(stats)
		if err != nil {
			return err
		}
		fmt.Println(string(line))
	}
}

func main() {
	if err := run(); err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
}
