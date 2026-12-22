"""Application configuration for the CDE Building Vertical pipeline."""

from __future__ import annotations

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parents[1]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(BASE_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_host: str = "0.0.0.0"
    app_port: int = 8095
    log_level: str = "INFO"

    # Standard Webhooks signing secret (whsec_<base64>)
    webhook_secret: str = "whsec_Y2RlLWxvY2FsLWRldi13ZWJob29rLXNlY3JldC0yMDI2"
    webhook_tolerance_seconds: int = 300

    # Storage backend: "memory" or "postgres"
    storage_backend: str = "memory"
    database_url: str = "postgresql://cdeadmin:cdepassword123@localhost:5433/cde_datamart"

    # Redis (optional hot-path cache & stream publisher)
    redis_enabled: bool = False
    redis_url: str = "redis://localhost:6380/2"
    redis_stream_live: str = "cde:building:power:enriched"
    redis_stream_simulated: str = "cde:building:power:simulated"

    # MinIO / Local Lakehouse
    minio_enabled: bool = False
    minio_endpoint: str = "http://localhost:9000"
    minio_access_key: str = "cdeadmin"
    minio_secret_key: str = "cdepassword123"
    minio_bucket_raw: str = "lake-raw"
    minio_bucket_curated: str = "lake-curated"
    minio_bucket_publish: str = "lake-publish"
    local_lake_dir: str = str(BASE_DIR / ".lake")

    # MQTT (optional live subscriber + publisher on cde-mosquitto)
    mqtt_enabled: bool = False
    mqtt_publish_enabled: bool = False
    mqtt_host: str = "localhost"
    mqtt_port: int = 1883
    mqtt_username: str | None = None
    mqtt_password: str | None = None
    mqtt_pub_username: str | None = None
    mqtt_pub_password: str | None = None
    mqtt_topic: str = "schools/+/power/+/events"

    # Niagara 10s heartbeat & staleness watchdog
    niagara_stale_threshold_seconds: int = 60
    niagara_watchdog_interval_seconds: int = 15
    niagara_watchdog_enabled: bool = False

    # HikCentral Pro (Hikvision) OpenAPI V3.1.1 integration (outbound AK/SK optional; inbound webhook always active)
    hikvision_enabled: bool = False
    hikvision_base_url: str = ""
    hikvision_app_key: str = ""
    hikvision_app_secret: str = ""
    hikvision_user_id: str = "admin"
    hikvision_webhook_token: str = ""
    hikvision_verify_ssl: bool = False
    hikvision_default_school_id: str = "MOE_BOYS_SCHOOL"

    # Navori QL SaaS Digital Signage integration (pull-based fleet + playlists + guarded TriggerContent)
    navori_enabled: bool = False
    navori_base_url: str = "https://saas.navori.com/navoriservice/api"
    navori_login: str = ""
    navori_password: str = ""
    navori_poll_interval_seconds: int = 60
    navori_stale_contact_minutes: int = 15
    navori_allowed_player_ids: str = ""
    navori_allowed_group_ids: str = "150333"
    navori_timezone: str = "Asia/Riyadh"
    navori_verify_ssl: bool = True

    # Ontology & Startup Sync (directory loads all site .ttl files, e.g. SCH042 + Optergy BACnet)
    ontology_ttl_path: str = str(BASE_DIR / "ontology")
    ontology_version: str = "1.4.0"
    sync_on_startup: bool = False
    auto_refresh_gold: bool = True

    # Optional Hot-Path downstream i-MOPS forwarding
    imops_webhook_url: str | None = None

    # Direct CR2 SIEM structured audit emission -> Logstash TCP :5001 (non-blocking)
    cr2_audit_enabled: bool = False
    cr2_audit_host: str = "cde-logstash"
    cr2_audit_port: int = 5001
    cr2_audit_timeout_s: float = 0.25


def get_settings() -> Settings:
    return Settings()
