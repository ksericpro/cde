package main

import (
	"os"
	"strconv"
	"strings"
)

type Category struct {
	ID    string `json:"id"`
	Label string `json:"label"`
	Icon  string `json:"icon"`
}

type ServiceURLs struct {
	Local      *string `json:"local"`
	LAN        *string `json:"lan"`
	Cloudflare *string `json:"cloudflare"`
}

type TCPTarget struct {
	Host string
	Port int
}

type ProbeSpec struct {
	Type         string
	Targets      []string
	ExpectStatus []int
	TCPTargets   []TCPTarget
	WSTargets    []TCPTarget
	WSSHost      string
	WSSPort      int
}

type Service struct {
	ID              string      `json:"id"`
	Name            string      `json:"name"`
	Category        string      `json:"category"`
	MedallionTier   string      `json:"medallionTier,omitempty"`
	Description     string      `json:"description"`
	Container       string      `json:"container"`
	Ports           []string    `json:"ports"`
	Protocol        string      `json:"protocol"`
	Embeddable      bool        `json:"embeddable"`
	EmbedNote       string      `json:"embedNote,omitempty"`
	CopyOnly        bool        `json:"copyOnly,omitempty"`
	EndpointDisplay string      `json:"endpointDisplay,omitempty"`
	AllowedRoles    []string    `json:"allowedRoles"`
	URLs            ServiceURLs `json:"urls"`
	CredentialsHint string      `json:"credentialsHint"`
	ProbeType       string      `json:"probeType"`
	Probe           *ProbeSpec  `json:"-"`
}

type Tunnel struct {
	ID     string     `json:"id"`
	Name   string     `json:"name"`
	URL    string     `json:"url"`
	Target string     `json:"target"`
	Probe  *ProbeSpec `json:"-"`
}

type AppMeta struct {
	Name               string         `json:"name"`
	Version            string         `json:"version"`
	Runtime            string         `json:"runtime"`
	PollIntervalMs     int            `json:"pollIntervalMs"`
	ProbeTimeoutMs     int            `json:"probeTimeoutMs"`
	ProbeCloudflare    bool           `json:"probeCloudflare"`
	LANHost            string         `json:"lanHost"`
	CFPortal           string         `json:"cfPortal"`
	LogtoEndpoint      string         `json:"logtoEndpoint"`
	LogtoAdminEndpoint string         `json:"logtoAdminEndpoint"`
	Auth               *ClientAuthDTO `json:"auth,omitempty"`
}

type PortalConfig struct {
	App        AppMeta    `json:"app"`
	Categories []Category `json:"categories"`
	Services   []Service  `json:"services"`
	Tunnels    []Tunnel   `json:"tunnels"`
}

func envOr(key, fallback string) string {
	if v := strings.TrimSpace(os.Getenv(key)); v != "" {
		return v
	}
	return fallback
}

func envIntOr(key string, fallback int) int {
	if v := strings.TrimSpace(os.Getenv(key)); v != "" {
		if n, err := strconv.Atoi(v); err == nil {
			return n
		}
	}
	return fallback
}

func strPtr(s string) *string {
	if s == "" {
		return nil
	}
	return &s
}

func loadPortalConfig() PortalConfig {
	lanHost := envOr("CDE_LAN_HOST", "192.168.50.197")
	imopsURL := envOr("IMOPS_BASE_URL", "http://"+lanHost+":13000")
	cfKong := envOr("CF_KONG_URL", "https://isems-office-cde.somesolutions.xyz")
	cfCedalo := envOr("CF_CEDALO_URL", "https://isems-office-cde-celado.somesolutions.xyz")
	cfMQTTHost := envOr("CF_MQTT_HOST", "isems-office-cde-mq.somesolutions.xyz")
	cfPortal := envOr("CF_PORTAL_URL", "")
	logtoEndpoint := strings.TrimRight(envOr("LOGTO_ENDPOINT", "http://localhost:3001"), "/")
	logtoAdminEndpoint := strings.TrimRight(envOr("LOGTO_ADMIN_ENDPOINT", "http://localhost:3002"), "/")
	logtoPort := envOr("LOGTO_PORT", "3001")
	logtoAdminPort := envOr("LOGTO_ADMIN_PORT", "3002")
	cfLogto := strings.TrimRight(envOr("CF_LOGTO_URL", ""), "/")
	cfLogtoAdmin := strings.TrimRight(envOr("CF_LOGTO_ADMIN_URL", ""), "/")

	var cfLogtoOIDC *string
	if cfLogto != "" {
		cfLogtoOIDC = strPtr(cfLogto + "/oidc/.well-known/openid-configuration")
	}

	categories := []Category{
		{ID: "identity", Label: "Identity & SSO (Logto)", Icon: "lock"},
		{ID: "mq", Label: "Message Queue (MQTT & Cedalo)", Icon: "radio"},
		{ID: "lakehouse", Label: "Medallion Data Lakehouse (Bronze → Silver → Gold)", Icon: "database"},
		{ID: "gateway", Label: "API Gateway & WAF (Kong)", Icon: "shield"},
		{ID: "orchestration", Label: "Workflow Orchestration (n8n)", Icon: "workflow"},
		{ID: "edge", Label: "Edge Adapters & iMOPS", Icon: "cpu"},
		{ID: "observability", Label: "Observability & Logs (Grafana / ELK)", Icon: "activity"},
	}

	services := []Service{
		// 1. Identity & SSO (Logto)
		{
			ID:              "logto-console",
			Name:            "Logto Admin Console (SSO & RBAC)",
			Category:        "identity",
			Description:     "Self-hosted OIDC / OAuth 2.0 Identity Provider. Manage users, CDE roles (ADMIN, OPERATOR, FIELD_RESPONDER), and SSO apps.",
			Container:       "cde-logto",
			Ports:           []string{logtoAdminPort + " (Admin Console)"},
			Protocol:        "OIDC / HTTP",
			Embeddable:      false,
			AllowedRoles:    []string{"ADMIN"},
			URLs:            ServiceURLs{Local: strPtr("http://localhost:" + logtoAdminPort), LAN: strPtr("http://" + lanHost + ":" + logtoAdminPort), Cloudflare: strPtr(cfLogtoAdmin)},
			CredentialsHint: "Create admin account on first visit at :" + logtoAdminPort,
			Probe: &ProbeSpec{
				Type:         "http",
				Targets:      []string{"http://cde-logto:3002/", "http://host.docker.internal:" + logtoAdminPort + "/"},
				ExpectStatus: []int{200, 301, 302, 303},
			},
		},
		{
			ID:              "logto-core",
			Name:            "Logto OIDC Core Engine",
			Category:        "identity",
			Description:     "Central OIDC Discovery (/.well-known/openid-configuration), Token Issuer, and JWT signing service backed by PostgreSQL.",
			Container:       "cde-logto / cde-logto-db",
			Ports:           []string{logtoPort + " (OIDC Core)"},
			Protocol:        "OIDC / OAuth 2.0",
			Embeddable:      false,
			AllowedRoles:    []string{"ADMIN", "SENIOR_ENGINEER"},
			URLs:            ServiceURLs{Local: strPtr("http://localhost:" + logtoPort + "/oidc/.well-known/openid-configuration"), LAN: strPtr("http://" + lanHost + ":" + logtoPort + "/oidc/.well-known/openid-configuration"), Cloudflare: cfLogtoOIDC},
			CredentialsHint: "Issuer: " + logtoEndpoint + "/oidc",
			Probe: &ProbeSpec{
				Type:         "http",
				Targets:      []string{"http://cde-logto:3001/oidc/.well-known/openid-configuration", "http://host.docker.internal:" + logtoPort + "/oidc/.well-known/openid-configuration"},
				ExpectStatus: []int{200},
			},
		},

		// 2. Message Queue (MQTT & Cedalo)
		{
			ID:              "cedalo-ui",
			Name:            "Cedalo MQTT Management Center",
			Category:        "mq",
			Description:     "Manage per-topic Mosquitto Dynamic Security roles, client credentials, Zero-Trust ACLs, and live Topic Tree.",
			Container:       "cde-mq-ui",
			Ports:           []string{"8089 (Host)", "8088 (Internal)"},
			Protocol:        "HTTP / HTTPS",
			Embeddable:      true,
			AllowedRoles:    []string{"ADMIN", "SENIOR_ENGINEER"},
			URLs:            ServiceURLs{Local: strPtr("http://localhost:8089"), LAN: strPtr("http://" + lanHost + ":8089"), Cloudflare: strPtr(cfCedalo)},
			CredentialsHint: "admin (see MQ/.env MMC_ADMIN_PASSWORD)",
			Probe: &ProbeSpec{
				Type:         "http",
				Targets:      []string{"http://cde-mq-ui:8088/", "http://host.docker.internal:8089/"},
				ExpectStatus: []int{200, 302, 303},
			},
		},
		{
			ID:              "mosquitto-broker",
			Name:            "Mosquitto MQTT Broker (TCP + WSS)",
			Category:        "mq",
			Description:     "Eclipse Mosquitto 2 broker with deny-by-default Dynamic Security. TCP :1883 internal, WS :9002 for Cloudflare WSS.",
			Container:       "cde-mosquitto",
			Ports:           []string{"1883 (TCP)", "9002 (WS)"},
			Protocol:        "MQTT / WSS",
			Embeddable:      false,
			CopyOnly:        true,
			EndpointDisplay: "wss://" + cfMQTTHost + ":443",
			AllowedRoles:    []string{"ADMIN", "SENIOR_ENGINEER", "OPERATOR", "EXTERNAL_PARTNER"},
			URLs:            ServiceURLs{Local: strPtr("ws://localhost:9002"), LAN: strPtr("ws://" + lanHost + ":9002"), Cloudflare: strPtr("wss://" + cfMQTTHost + ":443")},
			CredentialsHint: "Publisher: cde-publisher | Subscribers: per-topic clients in Cedalo UI",
			Probe: &ProbeSpec{
				Type:       "mqtt-ws",
				TCPTargets: []TCPTarget{{Host: "cde-mosquitto", Port: 1883}, {Host: "host.docker.internal", Port: 1883}},
				WSTargets:  []TCPTarget{{Host: "cde-mosquitto", Port: 9001}, {Host: "host.docker.internal", Port: 9002}},
			},
		},

		// 3. Medallion Data Lakehouse (Bronze -> Silver -> Gold)
		{
			ID:              "gold-explorer",
			Name:            "Gold Data Mart Web Explorer",
			Category:        "lakehouse",
			MedallionTier:   "GOLD",
			Description:     "Browse published Gold security KPIs, incident hotspots, SLA compliance, device reliability, and BACnet sensors.",
			Container:       "cde-datamart-etl",
			Ports:           []string{"8090 (HTTP)"},
			Protocol:        "HTTP / REST",
			Embeddable:      true,
			AllowedRoles:    []string{"ADMIN", "SENIOR_ENGINEER", "OPERATOR", "EXTERNAL_PARTNER"},
			URLs:            ServiceURLs{Local: strPtr("http://localhost:8090/"), LAN: strPtr("http://" + lanHost + ":8090/"), Cloudflare: strPtr(cfKong + "/api/v1/datamart/security/kpis")},
			CredentialsHint: "Kong Key: cde_live_demo_2026_key (when via Kong)",
			Probe: &ProbeSpec{
				Type:         "http",
				Targets:      []string{"http://cde-datamart-etl:8090/health", "http://cde-datamart-etl:8090/", "http://host.docker.internal:8090/health"},
				ExpectStatus: []int{200},
			},
		},
		{
			ID:              "data-catalog",
			Name:            "Data Catalogue & API Key Portal",
			Category:        "lakehouse",
			MedallionTier:   "GOLD",
			Description:     "Self-service dataset catalog, Bronze/Silver/Gold schema reference, CSV exports, and consumer API keys.",
			Container:       "cde-datamart-etl",
			Ports:           []string{"8090 (/catalog)"},
			Protocol:        "HTTP",
			Embeddable:      true,
			AllowedRoles:    []string{"ADMIN", "SENIOR_ENGINEER", "OPERATOR", "EXTERNAL_PARTNER"},
			URLs:            ServiceURLs{Local: strPtr("http://localhost:8090/catalog"), LAN: strPtr("http://" + lanHost + ":8090/catalog")},
			CredentialsHint: "Local / LAN portal",
			Probe: &ProbeSpec{
				Type:         "http",
				Targets:      []string{"http://cde-datamart-etl:8090/catalog", "http://host.docker.internal:8090/catalog"},
				ExpectStatus: []int{200},
			},
		},
		{
			ID:              "minio-console",
			Name:            "MinIO Medallion S3 Object Browser",
			Category:        "lakehouse",
			MedallionTier:   "BRONZE / SILVER / GOLD",
			Description:     "S3 Medallion Lakehouse buckets: lake-raw (Bronze .json.gz), lake-curated (Silver), and lake-publish (Gold JSON/CSV).",
			Container:       "cde-minio",
			Ports:           []string{"9001 (Console)", "9000 (S3 API)"},
			Protocol:        "S3 / HTTP",
			Embeddable:      false,
			AllowedRoles:    []string{"ADMIN", "SENIOR_ENGINEER"},
			URLs:            ServiceURLs{Local: strPtr("http://localhost:9001"), LAN: strPtr("http://" + lanHost + ":9001")},
			CredentialsHint: "cdeadmin (see datamart/.env)",
			Probe: &ProbeSpec{
				Type:         "http",
				Targets:      []string{"http://cde-minio:9000/minio/health/live", "http://host.docker.internal:9000/minio/health/live"},
				ExpectStatus: []int{200},
			},
		},
		{
			ID:              "datamart-postgres",
			Name:            "PostgreSQL Medallion Data Mart DB",
			Category:        "lakehouse",
			MedallionTier:   "RAW / SILVER / MART",
			Description:     "PostgreSQL 16 analytical Star Schema store (raw.*, silver.*, mart_security.*) powering <5ms BI & REST queries.",
			Container:       "cde-datamart-db",
			Ports:           []string{"5433 (Host)", "5432 (Internal)"},
			Protocol:        "PostgreSQL",
			Embeddable:      false,
			EndpointDisplay: "postgresql://cdeadmin@localhost:5433/cde_datamart",
			AllowedRoles:    []string{"ADMIN", "SENIOR_ENGINEER"},
			CredentialsHint: "cdeadmin / cde_datamart",
			Probe: &ProbeSpec{
				Type:       "tcp",
				TCPTargets: []TCPTarget{{Host: "cde-datamart-db", Port: 5432}, {Host: "host.docker.internal", Port: 5433}},
			},
		},

		// 4. API Gateway & WAF (Kong)
		{
			ID:              "kong-manager",
			Name:            "Kong Manager UI",
			Category:        "gateway",
			Description:     "Manage Kong OSS 3.9 services, routes, consumers, API keys, and rate-limit plugins.",
			Container:       "kong-gateway",
			Ports:           []string{"8002 (UI)", "8001 (Admin)"},
			Protocol:        "HTTP",
			Embeddable:      true,
			AllowedRoles:    []string{"ADMIN", "SENIOR_ENGINEER"},
			URLs:            ServiceURLs{Local: strPtr("http://localhost:8002"), LAN: strPtr("http://" + lanHost + ":8002")},
			CredentialsHint: "Local / LAN admin UI (no login locally)",
			Probe: &ProbeSpec{
				Type:         "http",
				Targets:      []string{"http://kong-gateway:8001/status", "http://host.docker.internal:8001/status"},
				ExpectStatus: []int{200},
			},
		},
		{
			ID:              "kong-proxy",
			Name:            "Kong API Proxy & WAF",
			Category:        "gateway",
			Description:     "Perimeter HTTPS/HTTP ingress with key-auth, basic-auth, ACLs, and Redis 30 req/10s WAF lockout.",
			Container:       "kong-gateway",
			Ports:           []string{"8088 (HTTP)", "8443 (HTTPS)"},
			Protocol:        "HTTPS / REST",
			Embeddable:      false,
			AllowedRoles:    []string{"ADMIN", "SENIOR_ENGINEER", "OPERATOR"},
			URLs:            ServiceURLs{Local: strPtr("http://localhost:8088"), LAN: strPtr("http://" + lanHost + ":8088"), Cloudflare: strPtr(cfKong)},
			CredentialsHint: "Protected per-route via X-API-Key or Basic Auth",
			Probe: &ProbeSpec{
				Type:         "http",
				Targets:      []string{"http://kong-gateway:8000", "http://host.docker.internal:8088"},
				ExpectStatus: []int{200, 401, 403, 404},
			},
		},
		{
			ID:              "kong-redis",
			Name:            "Kong WAF Redis Jail",
			Category:        "gateway",
			Description:     "In-memory sliding burst window (waf:rate:<ip>) and 60s IP penalty lockout store (fail-open).",
			Container:       "kong-redis",
			Ports:           []string{"6380 (Host)", "6379 (Internal)"},
			Protocol:        "Redis RESP",
			Embeddable:      false,
			EndpointDisplay: "kong-redis:6379 (host :6380)",
			AllowedRoles:    []string{"ADMIN", "SENIOR_ENGINEER"},
			CredentialsHint: "Internal cde-network service",
			Probe: &ProbeSpec{
				Type:       "tcp",
				TCPTargets: []TCPTarget{{Host: "kong-redis", Port: 6379}, {Host: "host.docker.internal", Port: 6380}},
			},
		},

		// 5. Workflow Orchestration (n8n)
		{
			ID:              "n8n-studio",
			Name:            "n8n Automation Studio",
			Category:        "orchestration",
			Description:     "Proscalar webhook classifier, office-hours door suppression, TPI polling, and MQTT/iMOPS flows.",
			Container:       "n8n-server / n8n-proxy",
			Ports:           []string{"5678 (HTTPS)"},
			Protocol:        "HTTPS",
			Embeddable:      true,
			EmbedNote:       "iFrame-ready (SameSite=None; Secure). Accept local self-signed cert once if embedding locally.",
			AllowedRoles:    []string{"ADMIN", "SENIOR_ENGINEER", "OPERATOR"},
			URLs:            ServiceURLs{Local: strPtr("https://localhost:5678"), LAN: strPtr("https://" + lanHost + ":5678")},
			CredentialsHint: "n8n local admin account",
			Probe: &ProbeSpec{
				Type:         "http",
				Targets:      []string{"http://n8n-server:5678/healthz", "https://host.docker.internal:5678/healthz"},
				ExpectStatus: []int{200},
			},
		},

		// 6. Edge Adapters & iMOPS
		{
			ID:              "bacnet-adapter",
			Name:            "MITEC BACnet Edge Adapter",
			Category:        "edge",
			Description:     "Live status for zaarr-bacnet-gw-01 (Optergy P864, 12 environmental & safety dry-contact sensors).",
			Container:       "cde-datamart-etl",
			Ports:           []string{"8090 (/api/v1/bacnet/status)"},
			Protocol:        "HTTP / JSON",
			Embeddable:      true,
			AllowedRoles:    []string{"ADMIN", "SENIOR_ENGINEER", "OPERATOR"},
			URLs:            ServiceURLs{Local: strPtr("http://localhost:8090/api/v1/bacnet/status"), LAN: strPtr("http://" + lanHost + ":8090/api/v1/bacnet/status"), Cloudflare: strPtr(cfKong + "/api/v1/bacnet/status")},
			CredentialsHint: "Via Kong requires X-API-Key: zaarr-bacnet-gw01-key-2026",
			Probe: &ProbeSpec{
				Type:         "http",
				Targets:      []string{"http://cde-datamart-etl:8090/api/v1/bacnet/status", "http://host.docker.internal:8090/api/v1/bacnet/status"},
				ExpectStatus: []int{200},
			},
		},
		{
			ID:              "imops-platform",
			Name:            "iMOPS Operational Platform",
			Category:        "edge",
			Description:     "Downstream incident command center, SOP automation, BACnet sensor updates, and Vizzio 3D Digital Twin.",
			Container:       "External Host (:13000)",
			Ports:           []string{"13000 (API)"},
			Protocol:        "HTTP / WS",
			Embeddable:      false,
			AllowedRoles:    []string{"ADMIN", "SENIOR_ENGINEER", "OPERATOR", "FIELD_RESPONDER"},
			URLs:            ServiceURLs{Local: strPtr("http://localhost:13000"), LAN: strPtr(imopsURL)},
			CredentialsHint: "Configured target: " + imopsURL,
			Probe: &ProbeSpec{
				Type:         "http",
				Targets:      []string{strings.TrimRight(imopsURL, "/") + "/health", imopsURL},
				ExpectStatus: []int{200, 301, 302, 401, 403, 404},
			},
		},

		// 7. Observability & Logs (Grafana / ELK)
		{
			ID:              "grafana-bi",
			Name:            "Grafana BI & Infra Dashboards",
			Category:        "observability",
			Description:     "Unified Security Data Mart BI dashboards, host CPU/RAM/disk telemetry, and Kong latency P95/P99.",
			Container:       "cde-grafana",
			Ports:           []string{"3000 (HTTP)"},
			Protocol:        "HTTP",
			Embeddable:      true,
			EmbedNote:       "Set GF_SECURITY_ALLOW_EMBEDDING=true in grafana/.env to embed inside Workspace.",
			AllowedRoles:    []string{"ADMIN", "SENIOR_ENGINEER", "OPERATOR"},
			URLs:            ServiceURLs{Local: strPtr("http://localhost:3000/d/cde-security-datamart"), LAN: strPtr("http://" + lanHost + ":3000/d/cde-security-datamart")},
			CredentialsHint: "admin (see grafana/.env) or Logto Generic OAuth",
			Probe: &ProbeSpec{
				Type:         "http",
				Targets:      []string{"http://cde-grafana:3000/api/health", "http://host.docker.internal:3000/api/health"},
				ExpectStatus: []int{200},
			},
		},
		{
			ID:              "prometheus-tsdb",
			Name:            "Prometheus TSDB",
			Category:        "observability",
			Description:     "15-second scrape engine collecting Node Exporter (:9100), cAdvisor (:8085), and Kong Prometheus metrics.",
			Container:       "cde-prometheus",
			Ports:           []string{"9090 (HTTP)"},
			Protocol:        "HTTP",
			Embeddable:      true,
			AllowedRoles:    []string{"ADMIN", "SENIOR_ENGINEER"},
			URLs:            ServiceURLs{Local: strPtr("http://localhost:9090/targets"), LAN: strPtr("http://" + lanHost + ":9090/targets")},
			CredentialsHint: "No login required locally",
			Probe: &ProbeSpec{
				Type:         "http",
				Targets:      []string{"http://cde-prometheus:9090/-/healthy", "http://host.docker.internal:9090/-/healthy"},
				ExpectStatus: []int{200},
			},
		},
		{
			ID:              "kibana-logs",
			Name:            "Kibana Log Analytics (ELK)",
			Category:        "observability",
			Description:     "Centralized search & log analytics across Kong access logs, n8n workflows, iMOPS, and containers.",
			Container:       "cde-kibana",
			Ports:           []string{"5601 (HTTP)"},
			Protocol:        "HTTP",
			Embeddable:      true,
			AllowedRoles:    []string{"ADMIN", "SENIOR_ENGINEER", "OPERATOR"},
			URLs:            ServiceURLs{Local: strPtr("http://localhost:5601"), LAN: strPtr("http://" + lanHost + ":5601")},
			CredentialsHint: "Local ELK Stack",
			Probe: &ProbeSpec{
				Type:         "http",
				Targets:      []string{"http://cde-kibana:5601/api/status", "http://host.docker.internal:5601/api/status"},
				ExpectStatus: []int{200, 302},
			},
		},
		{
			ID:              "elasticsearch",
			Name:            "Elasticsearch Engine",
			Category:        "observability",
			Description:     "Full-text log index & analytics storage backing Kibana and Logstash pipelines.",
			Container:       "cde-elasticsearch",
			Ports:           []string{"9200 (HTTP)"},
			Protocol:        "HTTP / JSON",
			Embeddable:      false,
			AllowedRoles:    []string{"ADMIN", "SENIOR_ENGINEER"},
			URLs:            ServiceURLs{Local: strPtr("http://localhost:9200/_cluster/health?pretty"), LAN: strPtr("http://" + lanHost + ":9200/_cluster/health?pretty")},
			CredentialsHint: "Internal ELK cluster API",
			Probe: &ProbeSpec{
				Type:         "http",
				Targets:      []string{"http://cde-elasticsearch:9200/_cluster/health", "http://host.docker.internal:9200/_cluster/health"},
				ExpectStatus: []int{200},
			},
		},
	}

	for i := range services {
		if services[i].Probe != nil {
			services[i].ProbeType = services[i].Probe.Type
		} else {
			services[i].ProbeType = "none"
		}
	}

	tunnels := []Tunnel{
		{
			ID:     "cf-kong",
			Name:   "Cloudflare Edge — Kong API Gateway",
			URL:    cfKong,
			Target: "localhost:8088 (Kong Proxy)",
			Probe: &ProbeSpec{
				Type:         "http",
				Targets:      []string{cfKong},
				ExpectStatus: []int{200, 401, 403, 404},
			},
		},
		{
			ID:     "cf-mq",
			Name:   "Cloudflare Edge — Mosquitto WSS",
			URL:    "wss://" + cfMQTTHost + ":443",
			Target: "localhost:9002 (Mosquitto WS)",
			Probe: &ProbeSpec{
				Type:    "wss",
				WSSHost: cfMQTTHost,
				WSSPort: 443,
			},
		},
		{
			ID:     "cf-cedalo",
			Name:   "Cloudflare Edge — Cedalo MQTT UI",
			URL:    cfCedalo,
			Target: "localhost:8089 (Cedalo Admin UI)",
			Probe: &ProbeSpec{
				Type:         "http",
				Targets:      []string{cfCedalo},
				ExpectStatus: []int{200, 302, 303, 401, 403},
			},
		},
	}

	return PortalConfig{
		App: AppMeta{
			Name:               "CDE / dat-shift AI Command Portal",
			Version:            "1.2.0",
			Runtime:            "go",
			PollIntervalMs:     envIntOr("HEALTH_POLL_INTERVAL_MS", 15000),
			ProbeTimeoutMs:     envIntOr("HEALTH_PROBE_TIMEOUT_MS", 2500),
			ProbeCloudflare:    strings.EqualFold(envOr("PROBE_CLOUDFLARE", "true"), "true"),
			LANHost:            lanHost,
			CFPortal:           cfPortal,
			LogtoEndpoint:      logtoEndpoint,
			LogtoAdminEndpoint: logtoAdminEndpoint,
		},
		Categories: categories,
		Services:   services,
		Tunnels:    tunnels,
	}
}
