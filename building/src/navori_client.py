"""Navori QL SaaS REST API Client (QL API v2.25.0.0).

Implements all 8 MOE Digital Signage methods against
`POST https://saas.navori.com/navoriservice/api/{method}`:
  1. GetToken
  2. GetGroups
  3. GetPlayers
  4. GetPlayersById
  5. GetPlaylists
  6. GetPlaylistsById
  7. GetReportingDetails (same-day window in Asia/Riyadh)
  8. TriggerContent (Once / Release)
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from src.config import Settings

logger = logging.getLogger("cde.building.navori.client")


def _riyadh_tz(tz_name: str = "Asia/Riyadh") -> timezone:
    try:
        from zoneinfo import ZoneInfo

        return ZoneInfo(tz_name)  # type: ignore[return-value]
    except Exception:
        # Asia/Riyadh does not observe DST (fixed UTC+03:00)
        return timezone(timedelta(hours=3))


def riyadh_today_bounds(tz_name: str = "Asia/Riyadh", now: datetime | None = None) -> tuple[str, str]:
    """Return (start_iso, end_iso) for the current day in Riyadh local time."""
    tz = _riyadh_tz(tz_name)
    cur = (now or datetime.now(timezone.utc)).astimezone(tz)
    start = cur.replace(hour=0, minute=0, second=0, microsecond=0)
    end = cur.replace(hour=23, minute=59, second=59, microsecond=0)
    return start.strftime("%Y-%m-%dT%H:%M:%S"), end.strftime("%Y-%m-%dT%H:%M:%S")


class NavoriClient:
    """Async client for Navori QL SaaS with automatic Token acquisition & refresh."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._token: str | None = None

    @property
    def is_configured(self) -> bool:
        return bool(
            self.settings.navori_enabled
            and self.settings.navori_base_url
            and self.settings.navori_login
            and self.settings.navori_password
        )

    def _url(self, method: str) -> str:
        return f"{self.settings.navori_base_url.rstrip('/')}/{method.lstrip('/')}"

    async def get_token(self, *, force_refresh: bool = False) -> str:
        if self._token and not force_refresh:
            return self._token
        if not self.is_configured:
            raise RuntimeError(
                "Navori SaaS client is not configured (set NAVORI_ENABLED=true, NAVORI_LOGIN, NAVORI_PASSWORD)."
            )
        import httpx

        async with httpx.AsyncClient(
            verify=self.settings.navori_verify_ssl,
            timeout=15.0,
        ) as client:
            resp = await client.post(
                self._url("GetToken"),
                headers={"Accept": "application/json", "Content-Type": "application/json"},
                json={"Login": self.settings.navori_login, "Password": self.settings.navori_password},
            )
            resp.raise_for_status()
            data = resp.json()

        token = data.get("Token") or data.get("token")
        if str(data.get("Status", "")).upper() != "SUCCESS" or not token:
            raise RuntimeError(f"Navori GetToken failed: {data}")
        self._token = str(token)
        return self._token

    async def _post_auth(self, method: str, body: dict[str, Any], *, retry_auth: bool = True) -> dict[str, Any]:
        import httpx

        token = await self.get_token()
        headers = {
            "Accept": "application/json",
            "Content-Type": "application/json; charset=utf-8",
            "Token": token,
        }
        async with httpx.AsyncClient(
            verify=self.settings.navori_verify_ssl,
            timeout=20.0,
        ) as client:
            resp = await client.post(self._url(method), headers=headers, json=body)

            # Re-authenticate once if token expired
            if resp.status_code in (401, 403) and retry_auth:
                self._token = None
                return await self._post_auth(method, body, retry_auth=False)

            resp.raise_for_status()
            data = resp.json()

        status_str = str(data.get("Status", "")).upper()
        err_msg = str(data.get("Message") or data.get("Error") or "").lower()
        if (
            status_str
            and status_str != "SUCCESS"
            and retry_auth
            and (
                "TOKEN" in status_str
                or "AUTH" in status_str
                or "SESSION" in status_str
                or "token" in err_msg
                or "auth" in err_msg
            )
        ):
            logger.info("Navori %s returned Status=%s; refreshing token and retrying once", method, status_str)
            self._token = None
            return await self._post_auth(method, body, retry_auth=False)
        return data

    async def get_groups(self, *, filter_str: str = "") -> list[dict[str, Any]]:
        data = await self._post_auth("GetGroups", {"Filter": filter_str})
        return list(data.get("GroupList") or data.get("Groups") or [])

    async def get_players(self, *, filter_str: str = "") -> list[dict[str, Any]]:
        data = await self._post_auth("GetPlayers", {"Filter": filter_str})
        return list(data.get("PlayerList") or data.get("Players") or [])

    async def get_player_by_id(self, player_id: int) -> dict[str, Any]:
        data = await self._post_auth("GetPlayersById", {"IdList": [int(player_id)]})
        plist = data.get("PlayerList") or data.get("Players")
        if isinstance(plist, list) and plist:
            return dict(plist[0])
        if isinstance(data.get("Player"), dict):
            return dict(data["Player"])
        return dict(data)

    async def get_playlists(self, *, group_id: int | None = None) -> list[dict[str, Any]]:
        body: dict[str, Any] = {}
        if group_id is not None:
            body["GroupId"] = int(group_id)
        data = await self._post_auth("GetPlaylists", body)
        return list(data.get("PlaylistList") or data.get("Playlists") or [])

    async def get_playlist_by_id(self, playlist_id: int) -> dict[str, Any]:
        data = await self._post_auth("GetPlaylistsById", {"IdList": [int(playlist_id)]})
        plist = data.get("PlaylistList") or data.get("Playlists")
        if isinstance(plist, list) and plist:
            return dict(plist[0])
        if isinstance(data.get("Playlist"), dict):
            return dict(data["Playlist"])
        return dict(data)

    async def get_reporting_details(
        self,
        player_id: int,
        *,
        start_date: str | None = None,
        end_date: str | None = None,
    ) -> dict[str, Any]:
        s_dt, e_dt = riyadh_today_bounds(self.settings.navori_timezone)
        body = {
            "PlayerIdList": [int(player_id)],
            "StartDate": start_date or s_dt,
            "EndDate": end_date or e_dt,
        }
        return await self._post_auth("GetReportingDetails", body)

    async def trigger_content(
        self,
        *,
        player_id: int,
        action: str,
        playlist_id: int | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            "PlayerIdList": [int(player_id)],
            "Option": action,
            "PlaylistIdList": [int(playlist_id)] if playlist_id is not None else [],
            "MediaIdList": [],
            "TemplateIdList": [],
        }
        return await self._post_auth("TriggerContent", body)
