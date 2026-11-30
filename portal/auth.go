package main

import (
	"crypto/hmac"
	"crypto/rand"
	"crypto/sha256"
	"crypto/tls"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"slices"
	"strings"
	"time"
)

const (
	sessionCookieName = "cde_portal_session"
	oidcTxCookieName  = "cde_oidc_tx"
	sessionTTL        = 12 * time.Hour
	txTTL             = 10 * time.Minute
)

type AuthConfig struct {
	Mode             string
	Endpoint         string
	AdminEndpoint    string
	InternalEndpoint string
	AppID            string
	AppSecret        string
	PublicURL        string
	SessionSecret    string
	DefaultRole      string
	Scopes           string
}

type SessionUser struct {
	Authenticated bool     `json:"authenticated"`
	Mode          string   `json:"mode"`
	Sub           string   `json:"sub"`
	Name          string   `json:"name"`
	Username      string   `json:"username,omitempty"`
	Email         string   `json:"email"`
	Picture       string   `json:"picture,omitempty"`
	Roles         []string `json:"roles"`
	Exp           int64    `json:"exp,omitempty"`
}

type ClientAuthDTO struct {
	Mode          string       `json:"mode"`
	SSOEnabled    bool         `json:"ssoEnabled"`
	User          *SessionUser `json:"user"`
	AdminEndpoint string       `json:"adminEndpoint"`
	RedirectURI   string       `json:"redirectUri"`
	PostLogoutURI string       `json:"postLogoutUri"`
}

type oidcTx struct {
	State        string `json:"state"`
	CodeVerifier string `json:"codeVerifier"`
	RedirectURI  string `json:"redirectUri"`
	Exp          int64  `json:"exp"`
}

func loadAuthConfig() AuthConfig {
	endpoint := strings.TrimRight(envOr("LOGTO_ENDPOINT", ""), "/")
	adminEndpoint := strings.TrimRight(envOr("LOGTO_ADMIN_ENDPOINT", "http://localhost:3002"), "/")
	internalEndpoint := strings.TrimRight(envOr("LOGTO_INTERNAL_ENDPOINT", endpoint), "/")
	appID := envOr("LOGTO_APP_ID", "")
	appSecret := envOr("LOGTO_APP_SECRET", "")

	mode := "disabled"
	if endpoint != "" && appID != "" && appSecret != "" {
		mode = "sso_active"
	} else if endpoint != "" {
		mode = "setup_required"
	}

	return AuthConfig{
		Mode:             mode,
		Endpoint:         endpoint,
		AdminEndpoint:    adminEndpoint,
		InternalEndpoint: internalEndpoint,
		AppID:            appID,
		AppSecret:        appSecret,
		PublicURL:        strings.TrimRight(envOr("PORTAL_PUBLIC_URL", ""), "/"),
		SessionSecret:    envOr("PORTAL_SESSION_SECRET", "cde-portal-dev-session-secret-change-me"),
		DefaultRole:      strings.ToUpper(envOr("LOGTO_DEFAULT_ROLE", "ADMIN")),
		Scopes:           envOr("LOGTO_SCOPES", "openid profile email roles"),
	}
}

func b64url(b []byte) string {
	return base64.RawURLEncoding.EncodeToString(b)
}

func signToken(v any, secret string) (string, error) {
	raw, err := json.Marshal(v)
	if err != nil {
		return "", err
	}
	data := b64url(raw)
	mac := hmac.New(sha256.New, []byte(secret))
	mac.Write([]byte(data))
	sig := b64url(mac.Sum(nil))
	return data + "." + sig, nil
}

func verifyToken(token, secret string, dst any) bool {
	parts := strings.Split(token, ".")
	if len(parts) != 2 {
		return false
	}
	mac := hmac.New(sha256.New, []byte(secret))
	mac.Write([]byte(parts[0]))
	expected := b64url(mac.Sum(nil))
	if !hmac.Equal([]byte(parts[1]), []byte(expected)) {
		return false
	}
	raw, err := base64.RawURLEncoding.DecodeString(parts[0])
	if err != nil {
		return false
	}
	return json.Unmarshal(raw, dst) == nil
}

func requestOrigin(r *http.Request, cfg AuthConfig) string {
	if cfg.PublicURL != "" {
		return cfg.PublicURL
	}
	proto := "http"
	if fp := r.Header.Get("X-Forwarded-Proto"); fp != "" {
		proto = strings.TrimSpace(strings.Split(fp, ",")[0])
	} else if r.TLS != nil {
		proto = "https"
	}
	host := r.Header.Get("X-Forwarded-Host")
	if host == "" {
		host = r.Host
	}
	if host == "" {
		host = "localhost:8888"
	}
	return proto + "://" + host
}

func setSessionCookie(w http.ResponseWriter, r *http.Request, cfg AuthConfig, name, value string, maxAge int) {
	http.SetCookie(w, &http.Cookie{
		Name:     name,
		Value:    value,
		Path:     "/",
		MaxAge:   maxAge,
		HttpOnly: true,
		SameSite: http.SameSiteLaxMode,
		Secure:   strings.HasPrefix(requestOrigin(r, cfg), "https://"),
	})
}

func getSessionUser(r *http.Request, cfg AuthConfig) *SessionUser {
	if cfg.Mode != "sso_active" {
		return &SessionUser{
			Authenticated: true,
			Mode:          cfg.Mode,
			Sub:           "local-admin",
			Name:          "Local Administrator",
			Roles:         []string{cfg.DefaultRole},
		}
	}
	c, err := r.Cookie(sessionCookieName)
	if err != nil || c.Value == "" {
		return nil
	}
	var user SessionUser
	if !verifyToken(c.Value, cfg.SessionSecret, &user) {
		return nil
	}
	if user.Exp > 0 && time.Now().UnixMilli() > user.Exp {
		return nil
	}
	user.Authenticated = true
	user.Mode = "sso_active"
	user.Roles = normalizeRoles(user.Roles, cfg.DefaultRole)
	return &user
}

func normalizeRoles(raw []string, fallback string) []string {
	out := make([]string, 0, len(raw))
	for _, r := range raw {
		r = strings.ToUpper(strings.TrimSpace(r))
		if r != "" && !slices.Contains(out, r) {
			out = append(out, r)
		}
	}
	if len(out) == 0 {
		return []string{fallback}
	}
	return out
}

func extractRoles(claim any) []string {
	arr, ok := claim.([]any)
	if !ok {
		return nil
	}
	out := make([]string, 0, len(arr))
	for _, item := range arr {
		switch v := item.(type) {
		case string:
			out = append(out, v)
		case map[string]any:
			if name, ok := v["name"].(string); ok {
				out = append(out, name)
			}
		}
	}
	return out
}

func decodeJWTPayload(jwt string) map[string]any {
	parts := strings.Split(jwt, ".")
	if len(parts) < 2 {
		return map[string]any{}
	}
	raw, err := base64.RawURLEncoding.DecodeString(parts[1])
	if err != nil {
		return map[string]any{}
	}
	var claims map[string]any
	if err := json.Unmarshal(raw, &claims); err != nil {
		return map[string]any{}
	}
	return claims
}

func firstString(maps []map[string]any, keys ...string) string {
	for _, m := range maps {
		for _, k := range keys {
			if v, ok := m[k].(string); ok && strings.TrimSpace(v) != "" {
				return v
			}
		}
	}
	return ""
}

func handleStartLogin(w http.ResponseWriter, r *http.Request, cfg AuthConfig) {
	if cfg.Mode != "sso_active" {
		http.Redirect(w, r, "/login?error=logto_not_configured", http.StatusFound)
		return
	}

	stateBytes := make([]byte, 24)
	verifierBytes := make([]byte, 32)
	_, _ = rand.Read(stateBytes)
	_, _ = rand.Read(verifierBytes)

	state := hex.EncodeToString(stateBytes)
	codeVerifier := b64url(verifierBytes)
	challengeSum := sha256.Sum256([]byte(codeVerifier))
	codeChallenge := b64url(challengeSum[:])

	origin := requestOrigin(r, cfg)
	redirectURI := origin + "/auth/callback"

	txToken, err := signToken(oidcTx{
		State:        state,
		CodeVerifier: codeVerifier,
		RedirectURI:  redirectURI,
		Exp:          time.Now().Add(txTTL).UnixMilli(),
	}, cfg.SessionSecret)
	if err != nil {
		http.Redirect(w, r, "/login?error=tx_sign_failed", http.StatusFound)
		return
	}

	authURL, err := url.Parse(cfg.Endpoint + "/oidc/auth")
	if err != nil {
		http.Redirect(w, r, "/login?error=invalid_logto_endpoint", http.StatusFound)
		return
	}
	q := authURL.Query()
	q.Set("client_id", cfg.AppID)
	q.Set("redirect_uri", redirectURI)
	q.Set("response_type", "code")
	q.Set("scope", cfg.Scopes)
	q.Set("state", state)
	q.Set("code_challenge", codeChallenge)
	q.Set("code_challenge_method", "S256")
	q.Set("prompt", "consent")
	authURL.RawQuery = q.Encode()

	setSessionCookie(w, r, cfg, oidcTxCookieName, txToken, int(txTTL.Seconds()))
	http.Redirect(w, r, authURL.String(), http.StatusFound)
}

func handleOIDCCallback(w http.ResponseWriter, r *http.Request, cfg AuthConfig) {
	q := r.URL.Query()
	if errParam := q.Get("error"); errParam != "" {
		desc := q.Get("error_description")
		if desc == "" {
			desc = errParam
		}
		http.Redirect(w, r, "/login?error="+url.QueryEscape(desc), http.StatusFound)
		return
	}

	code := q.Get("code")
	state := q.Get("state")
	txCookie, err := r.Cookie(oidcTxCookieName)
	var tx oidcTx
	if err != nil || code == "" || state == "" || !verifyToken(txCookie.Value, cfg.SessionSecret, &tx) || tx.State != state || time.Now().UnixMilli() > tx.Exp {
		http.Redirect(w, r, "/login?error=invalid_oidc_state", http.StatusFound)
		return
	}

	httpClient := &http.Client{
		Timeout: 8 * time.Second,
		Transport: &http.Transport{
			TLSClientConfig: &tls.Config{InsecureSkipVerify: true},
		},
	}

	form := url.Values{
		"grant_type":    {"authorization_code"},
		"code":          {code},
		"redirect_uri":  {tx.RedirectURI},
		"code_verifier": {tx.CodeVerifier},
	}

	var endpointHost string
	if ep, err := url.Parse(cfg.Endpoint); err == nil {
		endpointHost = ep.Host
	}

	tokenReq, err := http.NewRequest(http.MethodPost, cfg.InternalEndpoint+"/oidc/token", strings.NewReader(form.Encode()))
	if err != nil {
		http.Redirect(w, r, "/login?error=token_req_failed", http.StatusFound)
		return
	}
	if endpointHost != "" {
		tokenReq.Host = endpointHost
	}
	tokenReq.Header.Set("Content-Type", "application/x-www-form-urlencoded")
	tokenReq.SetBasicAuth(cfg.AppID, cfg.AppSecret)

	tokenResp, err := httpClient.Do(tokenReq)
	if err != nil {
		http.Redirect(w, r, "/login?error="+url.QueryEscape(err.Error()), http.StatusFound)
		return
	}
	defer tokenResp.Body.Close()
	tokenBody, _ := io.ReadAll(io.LimitReader(tokenResp.Body, 1<<20))

	var tokenData map[string]any
	_ = json.Unmarshal(tokenBody, &tokenData)
	accessToken, _ := tokenData["access_token"].(string)
	if tokenResp.StatusCode != http.StatusOK || accessToken == "" {
		msg := firstString([]map[string]any{tokenData}, "error_description", "error")
		if msg == "" {
			msg = fmt.Sprintf("token HTTP %d", tokenResp.StatusCode)
		}
		http.Redirect(w, r, "/login?error="+url.QueryEscape(msg), http.StatusFound)
		return
	}

	idToken, _ := tokenData["id_token"].(string)
	idClaims := decodeJWTPayload(idToken)
	userInfo := map[string]any{}

	if meReq, err := http.NewRequest(http.MethodGet, cfg.InternalEndpoint+"/oidc/me", nil); err == nil {
		if endpointHost != "" {
			meReq.Host = endpointHost
		}
		meReq.Header.Set("Authorization", "Bearer "+accessToken)
		if meResp, err := httpClient.Do(meReq); err == nil {
			defer meResp.Body.Close()
			if meResp.StatusCode == http.StatusOK {
				_ = json.NewDecoder(io.LimitReader(meResp.Body, 1<<20)).Decode(&userInfo)
			}
		}
	}

	sources := []map[string]any{userInfo, idClaims}
	rawRoles := extractRoles(userInfo["roles"])
	if len(rawRoles) == 0 {
		rawRoles = extractRoles(idClaims["roles"])
	}

	sub := firstString(sources, "sub")
	if sub == "" {
		sub = "user"
	}
	name := firstString(sources, "name", "username", "email")
	if name == "" {
		name = "CDE User"
	}

	session := SessionUser{
		Sub:      sub,
		Name:     name,
		Username: firstString(sources, "username"),
		Email:    firstString(sources, "email"),
		Picture:  firstString(sources, "picture"),
		Roles:    normalizeRoles(rawRoles, cfg.DefaultRole),
		Exp:      time.Now().Add(sessionTTL).UnixMilli(),
	}

	sessionToken, err := signToken(session, cfg.SessionSecret)
	if err != nil {
		http.Redirect(w, r, "/login?error=session_sign_failed", http.StatusFound)
		return
	}

	setSessionCookie(w, r, cfg, sessionCookieName, sessionToken, int(sessionTTL.Seconds()))
	setSessionCookie(w, r, cfg, oidcTxCookieName, "", -1)
	http.Redirect(w, r, "/", http.StatusFound)
}

func handleLogout(w http.ResponseWriter, r *http.Request, cfg AuthConfig) {
	setSessionCookie(w, r, cfg, sessionCookieName, "", -1)
	target := "/login"
	if cfg.Mode == "sso_active" && cfg.Endpoint != "" {
		if endURL, err := url.Parse(cfg.Endpoint + "/oidc/session/end"); err == nil {
			q := endURL.Query()
			q.Set("client_id", cfg.AppID)
			q.Set("post_logout_redirect_uri", requestOrigin(r, cfg)+"/login")
			endURL.RawQuery = q.Encode()
			target = endURL.String()
		}
	}
	http.Redirect(w, r, target, http.StatusFound)
}

func userCanAccessService(user *SessionUser, svc Service) bool {
	if len(svc.AllowedRoles) == 0 {
		return true
	}
	if user == nil || len(user.Roles) == 0 {
		return false
	}
	if slices.Contains(user.Roles, "ADMIN") {
		return true
	}
	for _, r := range svc.AllowedRoles {
		if slices.Contains(user.Roles, r) {
			return true
		}
	}
	return false
}
