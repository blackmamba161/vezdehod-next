package main

import (
	"context"
	"errors"
	"strings"

	"github.com/sagernet/sing-box/adapter"
	"github.com/sagernet/sing-box/common/nextlog"
	"github.com/sagernet/sing-box/log"
	"github.com/sagernet/sing-box/option"
	R "github.com/sagernet/sing-box/route/rule"
	"github.com/sagernet/sing/common/json"
	"github.com/sagernet/sing/service"
)

type update struct {
	Revision  uint64            `json:"revision"`
	Rules     []option.Rule     `json:"rules"`
	DNS       []option.DNSRule  `json:"dns"`
	Outbounds []option.Outbound `json:"outbounds"`
	Services  map[int]string    `json:"services"`
}

func updatePolicy(ctx context.Context, data []byte) error {
	req, err := json.UnmarshalExtendedContext[update](ctx, data)
	if err != nil {
		return err
	}
	invalid := errors.New("invalid routing update")
	router := service.FromContext[adapter.Router](ctx)
	manager := service.FromContext[adapter.OutboundManager](ctx)
	logger := log.NewNOPFactory().Logger()
	if req.Revision != nextlog.Current().Revision+1 || req.Rules == nil || req.DNS == nil || len(req.Outbounds) > 4 || nextlog.Prefix < 1 || nextlog.Prefix > len(router.Rules()) || nextlog.DNSPrefix > len(nextlog.BaseDNS) {
		return invalid
	}
	g := &nextlog.Generation{Revision: req.Revision, Services: req.Services, Default: manager.Default().Tag(),
		Rules: append([]adapter.Rule(nil), router.Rules()[:nextlog.Prefix]...),
		DNS:   append([]adapter.DNSRule(nil), nextlog.BaseDNS[:nextlog.DNSPrefix]...)}
	wanted := map[string]bool{"vpn": true, "direct": true}
	for _, o := range req.Outbounds {
		if o.Type != "vless" || !strings.HasPrefix(o.Tag, "server-") || wanted[o.Tag] {
			return invalid
		}
		wanted[o.Tag] = true
	}
	for _, options := range req.Rules {
		rule, err := R.NewRule(ctx, logger, options, false)
		if err != nil {
			return err
		}
		target := "block"
		switch action := rule.Action().(type) {
		case *R.RuleActionRoute:
			if !wanted[action.Outbound] {
				return invalid
			}
			target = action.Outbound
		case *R.RuleActionReject:
		default:
			return invalid
		}
		if err = rule.Start(); err != nil {
			return err
		}
		g.Rules = append(g.Rules, rule)
		g.Targets = append(g.Targets, target)
	}
	for _, options := range req.DNS {
		rule, err := R.NewDNSRule(ctx, logger, options, true)
		if err != nil {
			return err
		}
		switch action := rule.Action().(type) {
		case *R.RuleActionDNSRoute:
			if action.Server != "vpn" && action.Server != "local" {
				return invalid
			}
		case *R.RuleActionReject:
		default:
			return invalid
		}
		if err = rule.Start(); err != nil {
			return err
		}
		g.DNS = append(g.DNS, rule)
	}
	var added []string
	for _, o := range req.Outbounds {
		if _, ok := manager.Outbound(o.Tag); ok {
			continue
		}
		if err = manager.Create(ctx, router, logger, o.Tag, o.Type, o.Options); err != nil {
			for _, tag := range added {
				_ = manager.Remove(tag)
			}
			return err
		}
		added = append(added, o.Tag)
	}
	nextlog.Publish(g)
	service.FromContext[adapter.DNSRouter](ctx).ClearCache()
	var remove []string
	for _, out := range manager.Outbounds() {
		if !wanted[out.Tag()] && strings.HasPrefix(out.Tag(), "server-") {
			remove = append(remove, out.Tag())
		}
	}
	for _, tag := range remove {
		_ = manager.Remove(tag)
	}
	return nil
}
