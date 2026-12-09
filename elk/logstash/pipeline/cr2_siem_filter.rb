# =============================================================================
# CR2 SIEM Log Normalizer & Secret Redactor (Logstash Ruby Filter)
#
# Transforms Kong Gateway TCP JSON logs, Filebeat container logs, and direct
# CDE audit events into the strict 9-field CR2 SIEM JSON contract defined in
# connectors/cr2-app-log-standard.pdf:
#   Required : time, component, log_type, user, source_ip, action, target, result
#   Failure  : reason (mandatory whenever result == "failure")
#   Optional : message (+ safe extras like http_status)
#
# Security & Compliance Guarantees:
#   - Strips ALL Kong/Beats/Logstash internal fields (headers, auth, cookies)
#   - Redacts Bearer/Basic/JWT tokens, whsec_ secrets, passwords, API keys, hex>=40
#   - Enforces the 6 CR2 log_type values only
#   - Drops noisy healthchecks and caps total serialized size well below 64 KB
# =============================================================================

require "json"
require "time"

ALLOWED_LOG_TYPES = %w[login admin_change api_call data_access error alert_sent].freeze
MAX_MESSAGE_CHARS = 1024
MAX_EVENT_BYTES = 60_000

SECRET_REGEXES = [
  [/\bBearer\s+[A-Za-z0-9\-._~+\/]+=*/i, "Bearer [REDACTED]"],
  [/\bBasic\s+[A-Za-z0-9+\/]{12,}={0,2}/i, "Basic [REDACTED]"],
  [/\bwhsec_[A-Za-z0-9+\/=_-]{8,}/, "whsec_[REDACTED]"],
  [/\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}/, "[REDACTED_JWT]"],
  [/\b(?:Set-Cookie|Cookie)\s*[:=]\s*[^\s;,"]+/i, "Cookie=[REDACTED]"],
  [/\b(?:password|passwd|pwd)\s*[:=]\s*[^\s;,"]+/i, "password=[REDACTED]"],
  [/\b(?:x-api-key|api[_-]?key|apikey)\s*[:=]\s*[A-Za-z0-9_\-]{8,}/i, "api_key=[REDACTED]"],
  [/\b[0-9a-f]{40,}\b/i, "[REDACTED_HEX]"]
].freeze

def register(_params)
  # No static parameters required
end

def redact_text(raw)
  return nil if raw.nil?
  text = raw.to_s.gsub(/[\r\n]+/, " ").strip
  return nil if text.empty?
  SECRET_REGEXES.each { |regex, replacement| text = text.gsub(regex, replacement) }
  text.length > MAX_MESSAGE_CHARS ? "#{text[0, MAX_MESSAGE_CHARS]}..." : text
end

def iso_time(event)
  explicit = event.get("time")
  if explicit.is_a?(String) && explicit =~ /\A\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})\z/
    return explicit
  end
  ts = event.get("@timestamp")
  return ts.time.utc.iso8601 if ts.respond_to?(:time)
  Time.now.utc.iso8601
end

def map_kong_event(event)
  req = event.get("request") || {}
  resp = event.get("response") || {}
  service = event.get("service") || {}
  consumer = event.get("consumer") || {}

  uri = (req["uri"] || "/").to_s
  # Drop routine health probes to keep SIEM focused on security/audit signals
  return nil if uri == "/health" || uri == "/status" || uri.start_with?("/minio/health")

  method = (req["method"] || "GET").to_s.upcase
  status = (resp["status"] || 200).to_i
  source_ip = (event.get("client_ip") || "0.0.0.0").to_s
  user = (consumer["username"] || consumer["custom_id"] || "anonymous").to_s
  service_name = (service["name"] || "kong-gateway").to_s

  # Strip query string from target so query params never leak tokens/keys
  clean_target = uri.split("?").first || "/"

  result = status >= 400 ? "failure" : "success"

  # Map to the 6 CR2 log_type categories
  log_type =
    if clean_target.start_with?("/api/auth", "/auth/", "/login", "/oidc")
      "login"
    elsif status == 401 || status == 403 || status == 429 || status >= 500
      "error"
    elsif clean_target.start_with?("/v1/datamart", "/v1/kg", "/api/v1/datamart", "/api/visualization")
      "data_access"
    elsif clean_target.start_with?("/v1/proscalar", "/v1/sicc", "/v1/power-events", "/va/", "/api/proscalar") && method == "POST"
      "api_call"
    else
      "api_call"
    end

  reason =
    if result == "failure"
      case status
      when 401 then "unauthorized_401"
      when 403 then "forbidden_403"
      when 404 then "not_found_404"
      when 429 then "rate_limit_or_waf_429"
      else "http_#{status}"
      end
    end

  out = {
    "time" => iso_time(event),
    "component" => "api-gateway",
    "log_type" => log_type,
    "user" => user,
    "source_ip" => source_ip,
    "action" => "#{method.downcase}_#{service_name}",
    "target" => clean_target,
    "result" => result,
    "http_status" => status,
    "message" => redact_text("Kong #{method} #{clean_target} -> HTTP #{status} (service=#{service_name})")
  }
  out["reason"] = reason if reason
  out
end

def map_container_event(event)
  raw_msg = redact_text(event.get("message"))
  return nil if raw_msg.nil?

  container_name = (
    event.get("[container][name]") ||
    event.get("[docker][container][name]") ||
    event.get("log_source") ||
    "cde-system"
  ).to_s.sub(/\A\//, "")

  # Drop noisy infra metric exporters from SIEM feed
  return nil if container_name =~ /cadvisor|prometheus|node-exporter/i

  # Only ship security/auth/admin/error/alert events from container stdout/stderr
  lower = raw_msg.downcase
  if lower.include?("login") || lower.include?("oidc") || lower.include?("sign_in") || lower.include?("auth")
    log_type = "login"
    action = "authenticate"
  elsif lower.include?("rbac") || lower.include?("acl") || lower.include?("role") || lower.include?("admin")
    log_type = "admin_change"
    action = "admin_operation"
  elsif lower.include?("alert") || lower.include?("alarm") || lower.include?("power_loss") || lower.include?("correlation")
    log_type = "alert_sent"
    action = "dispatch_alert"
  elsif lower.include?("error") || lower.include?("exception") || lower.include?("failed") || lower.include?("quarantined") || lower.include?("denied")
    log_type = "error"
    action = "service_error"
  else
    return nil
  end

  is_failure = lower.include?("error") || lower.include?("fail") || lower.include?("denied") ||
               lower.include?("unauthorized") || lower.include?("forbidden") || lower.include?("exception") ||
               lower.include?("quarantined")
  result = is_failure ? "failure" : "success"

  component =
    case container_name
    when /portal|logto/ then "cde-portal"
    when /building/ then "building-api"
    when /datamart/ then "datamart-etl"
    when /n8n/ then "n8n-workflow"
    when /mosquitto|mq/ then "mq-broker"
    when /kong/ then "api-gateway"
    when /imops/ then "imops-application"
    else container_name
    end

  out = {
    "time" => iso_time(event),
    "component" => component,
    "log_type" => log_type,
    "user" => "svc.#{component}",
    "source_ip" => "127.0.0.1",
    "action" => action,
    "target" => container_name,
    "result" => result,
    "message" => raw_msg
  }
  out["reason"] = "service_log_failure" if result == "failure"
  out
end

def map_direct_cr2_event(event)
  log_type = event.get("log_type").to_s
  return nil unless ALLOWED_LOG_TYPES.include?(log_type)

  result = event.get("result").to_s == "failure" ? "failure" : "success"
  reason = redact_text(event.get("reason"))
  reason = "unspecified_failure" if result == "failure" && (reason.nil? || reason.empty?)

  out = {
    "time" => iso_time(event),
    "component" => (event.get("component") || "cde-system").to_s,
    "log_type" => log_type,
    "user" => (event.get("user") || "system").to_s,
    "source_ip" => (event.get("source_ip") || "0.0.0.0").to_s,
    "action" => (event.get("action") || "event").to_s,
    "target" => (event.get("target") || "cde").to_s,
    "result" => result
  }
  out["reason"] = reason if reason
  msg = redact_text(event.get("message"))
  out["message"] = msg if msg
  status = event.get("http_status")
  out["http_status"] = status.to_i unless status.nil?
  out
end

def filter(event)
  normalized =
    if event.get("type") == "cr2_direct"
      map_direct_cr2_event(event)
    elsif event.get("type") == "kong" || event.get("request").is_a?(Hash)
      map_kong_event(event)
    else
      map_container_event(event)
    end

  if normalized.nil?
    event.cancel
    return []
  end

  # Enforce strict < 64 KB line budget
  if JSON.generate(normalized).bytesize >= MAX_EVENT_BYTES
    normalized["message"] = (normalized["message"] || "")[0, 256]
  end

  # Wipe ALL raw Logstash/Kong/Beats fields so only clean CR2 fields leave the pipeline
  event.to_hash.keys.each { |k| event.remove(k) unless k.start_with?("@metadata") }
  normalized.each { |k, v| event.set(k, v) unless v.nil? }

  [event]
end
