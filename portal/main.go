package main

import (
	"context"
	"encoding/json"
	"log"
	"net/http"
	"os"
	"os/signal"
	"path/filepath"
	"strings"
	"sync"
	"syscall"
	"time"
)

type portalServer struct {
	cfg       PortalConfig
	authCfg   AuthConfig
	publicDir string
	startedAt time.Time

	mu           sync.RWMutex
	latestHealth *HealthSnapshot
	probing      bool
	probeWaiters []chan HealthSnapshot
}

func newPortalServer(cfg PortalConfig, authCfg AuthConfig, publicDir string) *portalServer {
	return &portalServer{
		cfg:       cfg,
		authCfg:   authCfg,
		publicDir: publicDir,
		startedAt: time.Now(),
	}
}

func (s *portalServer) refreshHealth(ctx context.Context, force bool) HealthSnapshot {
	s.mu.Lock()
	if !force && s.latestHealth != nil {
		snap := *s.latestHealth
		s.mu.Unlock()
		return snap
	}
	if s.probing {
		ch := make(chan HealthSnapshot, 1)
		s.probeWaiters = append(s.probeWaiters, ch)
		s.mu.Unlock()
		return <-ch
	}
	s.probing = true
	s.mu.Unlock()

	snap := runAllProbes(ctx, s.cfg)

	s.mu.Lock()
	s.latestHealth = &snap
	s.probing = false
	waiters := s.probeWaiters
	s.probeWaiters = nil
	s.mu.Unlock()

	for _, ch := range waiters {
		ch <- snap
		close(ch)
	}
	return snap
}

func (s *portalServer) lastProbeAt() *string {
	s.mu.RLock()
	defer s.mu.RUnlock()
	if s.latestHealth == nil {
		return nil
	}
	ts := s.latestHealth.CheckedAt
	return &ts
}

func writeJSON(w http.ResponseWriter, status int, payload any) {
	w.Header().Set("Content-Type", "application/json; charset=utf-8")
	w.Header().Set("Cache-Control", "no-store")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(payload)
}

func (s *portalServer) serveStaticFile(w http.ResponseWriter, r *http.Request, relPath string) {
	clean := filepath.Clean(strings.TrimPrefix(relPath, "/"))
	if clean == "." || clean == "" {
		clean = "index.html"
	}
	full := filepath.Join(s.publicDir, clean)
	absPublic, _ := filepath.Abs(s.publicDir)
	absFull, _ := filepath.Abs(full)
	if !strings.HasPrefix(absFull, absPublic+string(filepath.Separator)) && absFull != absPublic {
		http.Error(w, "Forbidden", http.StatusForbidden)
		return
	}
	info, err := os.Stat(absFull)
	if err != nil || info.IsDir() {
		http.NotFound(w, r)
		return
	}
	if strings.HasSuffix(strings.ToLower(absFull), ".html") {
		w.Header().Set("Cache-Control", "no-cache")
	} else {
		w.Header().Set("Cache-Control", "public, max-age=300")
	}
	http.ServeFile(w, r, absFull)
}

func (s *portalServer) sanitizeConfig(user *SessionUser, r *http.Request) PortalConfig {
	allowedServices := make([]Service, 0, len(s.cfg.Services))
	usedCats := make(map[string]bool)
	for _, svc := range s.cfg.Services {
		if userCanAccessService(user, svc) {
			allowedServices = append(allowedServices, svc)
			usedCats[svc.Category] = true
		}
	}

	visibleCats := make([]Category, 0, len(s.cfg.Categories))
	for _, c := range s.cfg.Categories {
		if usedCats[c.ID] {
			visibleCats = append(visibleCats, c)
		}
	}

	origin := requestOrigin(r, s.authCfg)
	appMeta := s.cfg.App
	appMeta.Auth = &ClientAuthDTO{
		Mode:          s.authCfg.Mode,
		SSOEnabled:    s.authCfg.Mode == "sso_active",
		User:          user,
		AdminEndpoint: s.authCfg.AdminEndpoint,
		RedirectURI:   origin + "/auth/callback",
		PostLogoutURI: origin + "/login",
	}

	return PortalConfig{
		App:        appMeta,
		Categories: visibleCats,
		Services:   allowedServices,
		Tunnels:    s.cfg.Tunnels,
	}
}

func (s *portalServer) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	path := r.URL.Path

	switch path {
	case "/health":
		writeJSON(w, http.StatusOK, map[string]any{
			"status":      "ok",
			"service":     "cde-portal",
			"runtime":     "go",
			"authMode":    s.authCfg.Mode,
			"uptimeSec":   int64(time.Since(s.startedAt).Seconds()),
			"lastProbeAt": s.lastProbeAt(),
		})
		return

	case "/login":
		s.serveStaticFile(w, r, "login.html")
		return

	case "/auth/login":
		handleStartLogin(w, r, s.authCfg)
		return

	case "/auth/callback":
		handleOIDCCallback(w, r, s.authCfg)
		return

	case "/auth/logout":
		handleLogout(w, r, s.authCfg)
		return

	case "/auth/me":
		user := getSessionUser(r, s.authCfg)
		origin := requestOrigin(r, s.authCfg)
		writeJSON(w, http.StatusOK, map[string]any{
			"mode":          s.authCfg.Mode,
			"authenticated": user != nil,
			"user":          user,
			"adminEndpoint": s.authCfg.AdminEndpoint,
			"redirectUri":   origin + "/auth/callback",
			"postLogoutUri": origin + "/login",
		})
		return

	case "/styles.css":
		s.serveStaticFile(w, r, "styles.css")
		return
	}

	user := getSessionUser(r, s.authCfg)
	if user == nil {
		if strings.HasPrefix(path, "/api/") {
			writeJSON(w, http.StatusUnauthorized, map[string]string{
				"error":    "Authentication required",
				"loginUrl": "/auth/login",
			})
			return
		}
		http.Redirect(w, r, "/login", http.StatusFound)
		return
	}

	switch path {
	case "/api/config":
		writeJSON(w, http.StatusOK, s.sanitizeConfig(user, r))
		return

	case "/api/health":
		force := r.URL.Query().Get("refresh") == "1"
		snap := s.refreshHealth(r.Context(), force)
		writeJSON(w, http.StatusOK, snap)
		return
	}

	s.serveStaticFile(w, r, path)
}

func main() {
	port := envOr("PORTAL_INTERNAL_PORT", "8888")
	publicDir := envOr("PORTAL_PUBLIC_DIR", "./public")

	cfg := loadPortalConfig()
	authCfg := loadAuthConfig()
	ps := newPortalServer(cfg, authCfg, publicDir)

	ctx, stop := signal.NotifyContext(context.Background(), syscall.SIGTERM, syscall.SIGINT)
	defer stop()

	// Initial background probe + periodic heartbeat loop
	go ps.refreshHealth(ctx, true)
	pollInterval := time.Duration(max(5000, cfg.App.PollIntervalMs)) * time.Millisecond
	go func() {
		ticker := time.NewTicker(pollInterval)
		defer ticker.Stop()
		for {
			select {
			case <-ctx.Done():
				return
			case <-ticker.C:
				ps.refreshHealth(ctx, true)
			}
		}
	}()

	srv := &http.Server{
		Addr:              "0.0.0.0:" + port,
		Handler:           ps,
		ReadHeaderTimeout: 10 * time.Second,
	}

	go func() {
		log.Printf("[cde-portal] Go server listening on http://0.0.0.0:%s (auth mode: %s)", port, authCfg.Mode)
		log.Printf("[cde-portal] Monitoring %d CDE services and %d Cloudflare tunnels (interval: %s)", len(cfg.Services), len(cfg.Tunnels), pollInterval)
		if err := srv.ListenAndServe(); err != nil && err != http.ErrServerClosed {
			log.Fatalf("[cde-portal] server error: %v", err)
		}
	}()

	<-ctx.Done()
	log.Printf("[cde-portal] Shutting down gracefully...")
	shutdownCtx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	_ = srv.Shutdown(shutdownCtx)
}
