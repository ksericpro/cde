package main

import (
	"bufio"
	"context"
	"crypto/tls"
	"fmt"
	"io"
	"net"
	"net/http"
	"slices"
	"strings"
	"sync"
	"time"
)

type ProbeResult struct {
	ID        string `json:"id"`
	Status    string `json:"status"`
	LatencyMs int64  `json:"latencyMs"`
	Detail    string `json:"detail"`
	Target    string `json:"target"`
}

type HealthSummary struct {
	Total        int   `json:"total"`
	Up           int   `json:"up"`
	Degraded     int   `json:"degraded"`
	Down         int   `json:"down"`
	AvgLatencyMs int64 `json:"avgLatencyMs"`
	TunnelsTotal int   `json:"tunnelsTotal"`
	TunnelsUp    int   `json:"tunnelsUp"`
}

type HealthSnapshot struct {
	CheckedAt  string                 `json:"checkedAt"`
	DurationMs int64                  `json:"durationMs"`
	Summary    HealthSummary          `json:"summary"`
	Services   map[string]ProbeResult `json:"services"`
	Tunnels    map[string]ProbeResult `json:"tunnels"`
}

type singleProbe struct {
	ok        bool
	latencyMs int64
	detail    string
	target    string
}

func probeTCP(host string, port int, timeout time.Duration) singleProbe {
	start := time.Now()
	addr := net.JoinHostPort(host, fmt.Sprintf("%d", port))
	conn, err := net.DialTimeout("tcp", addr, timeout)
	ms := time.Since(start).Milliseconds()
	if err != nil {
		return singleProbe{ok: false, latencyMs: ms, detail: shortNetErr(err), target: addr}
	}
	_ = conn.Close()
	return singleProbe{ok: true, latencyMs: ms, detail: "TCP connected", target: addr}
}

func probeHTTP(rawURL string, expectStatus []int, timeout time.Duration) singleProbe {
	start := time.Now()
	client := &http.Client{
		Timeout: timeout,
		CheckRedirect: func(_ *http.Request, _ []*http.Request) error {
			return http.ErrUseLastResponse
		},
		Transport: &http.Transport{
			DialContext:         (&net.Dialer{Timeout: timeout}).DialContext,
			TLSClientConfig:     &tls.Config{InsecureSkipVerify: true},
			DisableKeepAlives:   true,
			TLSHandshakeTimeout: timeout,
		},
	}

	req, err := http.NewRequest(http.MethodGet, rawURL, nil)
	if err != nil {
		return singleProbe{ok: false, latencyMs: 0, detail: "invalid URL", target: rawURL}
	}
	req.Header.Set("User-Agent", "CDE-Portal-GoProber/1.2")

	resp, err := client.Do(req)
	ms := time.Since(start).Milliseconds()
	if err != nil {
		return singleProbe{ok: false, latencyMs: ms, detail: shortNetErr(err), target: rawURL}
	}
	_, _ = io.Copy(io.Discard, io.LimitReader(resp.Body, 4096))
	_ = resp.Body.Close()

	ok := false
	if len(expectStatus) > 0 {
		ok = slices.Contains(expectStatus, resp.StatusCode)
	} else {
		ok = resp.StatusCode >= 200 && resp.StatusCode < 400
	}
	return singleProbe{
		ok:        ok,
		latencyMs: ms,
		detail:    fmt.Sprintf("HTTP %d", resp.StatusCode),
		target:    rawURL,
	}
}

func probeWSUpgrade(host string, port int, useTLS bool, timeout time.Duration) singleProbe {
	start := time.Now()
	scheme := "ws"
	if useTLS {
		scheme = "wss"
	}
	target := fmt.Sprintf("%s://%s:%d", scheme, host, port)
	addr := net.JoinHostPort(host, fmt.Sprintf("%d", port))

	var conn net.Conn
	var err error
	dialer := &net.Dialer{Timeout: timeout}
	if useTLS {
		conn, err = tls.DialWithDialer(dialer, "tcp", addr, &tls.Config{
			ServerName:         host,
			InsecureSkipVerify: true,
		})
	} else {
		conn, err = dialer.Dial("tcp", addr)
	}
	if err != nil {
		return singleProbe{ok: false, latencyMs: time.Since(start).Milliseconds(), detail: shortNetErr(err), target: target}
	}
	defer conn.Close()
	_ = conn.SetDeadline(time.Now().Add(timeout))

	req := fmt.Sprintf(
		"GET / HTTP/1.1\r\nHost: %s:%d\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\nSec-WebSocket-Version: 13\r\nSec-WebSocket-Protocol: mqtt\r\n\r\n",
		host, port,
	)
	if _, err := conn.Write([]byte(req)); err != nil {
		return singleProbe{ok: false, latencyMs: time.Since(start).Milliseconds(), detail: shortNetErr(err), target: target}
	}

	line, err := bufio.NewReader(conn).ReadString('\n')
	ms := time.Since(start).Milliseconds()
	if err != nil {
		return singleProbe{ok: false, latencyMs: ms, detail: shortNetErr(err), target: target}
	}
	line = strings.TrimSpace(line)
	if strings.Contains(line, " 101 ") {
		return singleProbe{ok: true, latencyMs: ms, detail: "WS 101 Switching Protocols", target: target}
	}
	return singleProbe{ok: false, latencyMs: ms, detail: line, target: target}
}

func shortNetErr(err error) string {
	if err == nil {
		return ""
	}
	msg := err.Error()
	if strings.Contains(msg, "no such host") {
		return "ENOTFOUND"
	}
	if strings.Contains(msg, "connection refused") {
		return "ECONNREFUSED"
	}
	if strings.Contains(msg, "i/o timeout") || strings.Contains(msg, "deadline exceeded") {
		return "timeout"
	}
	if len(msg) > 64 {
		return msg[:64]
	}
	return msg
}

func fallbackTimeout(base time.Duration, isFallback bool) time.Duration {
	if isFallback && base > time.Second {
		return time.Second
	}
	return base
}

func probeOne(id string, spec *ProbeSpec, timeout time.Duration) ProbeResult {
	if spec == nil {
		return ProbeResult{ID: id, Status: "unknown", Detail: "No probe configured"}
	}

	switch spec.Type {
	case "http":
		var last singleProbe
		for _, u := range spec.Targets {
			t := fallbackTimeout(timeout, strings.Contains(u, "host.docker.internal"))
			res := probeHTTP(u, spec.ExpectStatus, t)
			if res.ok {
				return ProbeResult{ID: id, Status: "up", LatencyMs: res.latencyMs, Detail: res.detail, Target: res.target}
			}
			last = res
		}
		return ProbeResult{ID: id, Status: "down", LatencyMs: last.latencyMs, Detail: last.detail, Target: last.target}

	case "tcp":
		var last singleProbe
		for _, tgt := range spec.TCPTargets {
			t := fallbackTimeout(timeout, tgt.Host == "host.docker.internal")
			res := probeTCP(tgt.Host, tgt.Port, t)
			if res.ok {
				return ProbeResult{ID: id, Status: "up", LatencyMs: res.latencyMs, Detail: res.detail, Target: res.target}
			}
			last = res
		}
		return ProbeResult{ID: id, Status: "down", LatencyMs: last.latencyMs, Detail: last.detail, Target: last.target}

	case "mqtt-ws":
		var tcpRes, wsRes singleProbe
		var wg sync.WaitGroup
		wg.Add(2)
		go func() {
			defer wg.Done()
			for _, tgt := range spec.TCPTargets {
				res := probeTCP(tgt.Host, tgt.Port, fallbackTimeout(timeout, tgt.Host == "host.docker.internal"))
				tcpRes = res
				if res.ok {
					return
				}
			}
		}()
		go func() {
			defer wg.Done()
			for _, tgt := range spec.WSTargets {
				res := probeWSUpgrade(tgt.Host, tgt.Port, false, fallbackTimeout(timeout, tgt.Host == "host.docker.internal"))
				wsRes = res
				if res.ok {
					return
				}
			}
		}()
		wg.Wait()

		status := "down"
		if tcpRes.ok && wsRes.ok {
			status = "up"
		} else if tcpRes.ok || wsRes.ok {
			status = "degraded"
		}
		tcpText := tcpRes.detail
		if tcpRes.ok {
			tcpText = "OK"
		}
		wsText := wsRes.detail
		if wsRes.ok {
			wsText = "101 OK"
		}
		return ProbeResult{
			ID:        id,
			Status:    status,
			LatencyMs: max(tcpRes.latencyMs, wsRes.latencyMs),
			Detail:    fmt.Sprintf("TCP: %s | WS: %s", tcpText, wsText),
			Target:    fmt.Sprintf("%s & %s", tcpRes.target, wsRes.target),
		}

	case "wss":
		res := probeWSUpgrade(spec.WSSHost, spec.WSSPort, true, timeout)
		st := "down"
		if res.ok {
			st = "up"
		}
		return ProbeResult{ID: id, Status: st, LatencyMs: res.latencyMs, Detail: res.detail, Target: res.target}
	}

	return ProbeResult{ID: id, Status: "unknown", Detail: "Unsupported probe type"}
}

func runAllProbes(_ context.Context, cfg PortalConfig) HealthSnapshot {
	start := time.Now()
	timeout := time.Duration(cfg.App.ProbeTimeoutMs) * time.Millisecond
	if timeout <= 0 {
		timeout = 2500 * time.Millisecond
	}
	cfTimeout := max(timeout, 3500*time.Millisecond)

	svcResults := make([]ProbeResult, len(cfg.Services))
	tunResults := make([]ProbeResult, len(cfg.Tunnels))

	var wg sync.WaitGroup
	for i, svc := range cfg.Services {
		wg.Add(1)
		go func(idx int, s Service) {
			defer wg.Done()
			svcResults[idx] = probeOne(s.ID, s.Probe, timeout)
		}(i, svc)
	}

	if cfg.App.ProbeCloudflare {
		for i, tun := range cfg.Tunnels {
			wg.Add(1)
			go func(idx int, t Tunnel) {
				defer wg.Done()
				tunResults[idx] = probeOne(t.ID, t.Probe, cfTimeout)
			}(i, tun)
		}
	}
	wg.Wait()

	servicesMap := make(map[string]ProbeResult, len(svcResults))
	var up, degraded, down int
	var totalLat, latCount int64
	for _, r := range svcResults {
		servicesMap[r.ID] = r
		switch r.Status {
		case "up":
			up++
			totalLat += r.LatencyMs
			latCount++
		case "degraded":
			degraded++
		default:
			down++
		}
	}

	tunnelsMap := make(map[string]ProbeResult, len(tunResults))
	tunnelsUp := 0
	if cfg.App.ProbeCloudflare {
		for _, r := range tunResults {
			tunnelsMap[r.ID] = r
			if r.Status == "up" {
				tunnelsUp++
			}
		}
	}

	var avgLat int64
	if latCount > 0 {
		avgLat = totalLat / latCount
	}

	return HealthSnapshot{
		CheckedAt:  time.Now().UTC().Format(time.RFC3339Nano),
		DurationMs: time.Since(start).Milliseconds(),
		Summary: HealthSummary{
			Total:        len(svcResults),
			Up:           up,
			Degraded:     degraded,
			Down:         down,
			AvgLatencyMs: avgLat,
			TunnelsTotal: len(cfg.Tunnels),
			TunnelsUp:    tunnelsUp,
		},
		Services: servicesMap,
		Tunnels:  tunnelsMap,
	}
}
