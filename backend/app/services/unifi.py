"""
UniFi Controller integration — Classic controller or UniFi Dream Machine (UDM).

Auth modes:
  1. API key   — set api_key; uses X-API-KEY header, bypasses MFA entirely
  2. Password  — username + password; UDM needs controller_type="udm" for correct paths

Controller types:
  classic — login: POST /api/login       data: /api/s/{site}/...
  udm     — login: POST /api/auth/login  data: /proxy/network/api/s/{site}/...
"""
import re
from typing import Optional

import httpx

from .config_service import decrypt, read_config

BACKUP_TIMEOUT = 600          # the console answers only once the backup file is written
_BACKUP_URL = re.compile(r"(?:/proxy/network)?(/dl/(?:auto)?backup/[A-Za-z0-9][A-Za-z0-9_.-]*\.unf)")


class UniFiError(Exception):
    pass


class UniFiClient:
    def __init__(self, url: str, username: str = "", password: str = "",
                 site: str = "default", verify_ssl: bool = False,
                 api_key: str = "", controller_type: str = "classic"):
        self.base = url.rstrip("/")
        self.site = site
        self._creds = {"username": username, "password": password}
        self._verify = verify_ssl
        self._api_key = api_key.strip()
        self._is_udm = controller_type == "udm"
        self._client: Optional[httpx.AsyncClient] = None
        self._logged_in = False

    async def _ensure_client(self):
        if self._client is None:
            headers = {}
            if self._api_key:
                headers["X-API-KEY"] = self._api_key
            self._client = httpx.AsyncClient(
                verify=self._verify, timeout=15, headers=headers
            )

    async def login(self):
        await self._ensure_client()
        # API key auth — no login request needed
        if self._api_key:
            self._logged_in = True
            return
        login_path = "/api/auth/login" if self._is_udm else "/api/login"
        r = await self._client.post(f"{self.base}{login_path}", json=self._creds)
        r.raise_for_status()
        # UniFi OS wants this on every request that isn't a GET when signed in with a cookie
        if r.headers.get("x-csrf-token"):
            self._client.headers["X-CSRF-Token"] = r.headers["x-csrf-token"]
        self._logged_in = True

    async def _get(self, path: str) -> list[dict]:
        if not self._logged_in:
            await self.login()
        prefix = "/proxy/network" if self._is_udm else ""
        r = await self._client.get(f"{self.base}{prefix}/api/s/{self.site}/{path}")
        r.raise_for_status()
        return r.json().get("data", [])

    # ── Public methods ────────────────────────────────────────────────────────

    async def get_clients(self) -> list[dict]:
        """All currently connected clients with IP, MAC, VLAN, hostname, signal."""
        return await self._get("stat/sta")

    async def get_devices(self) -> list[dict]:
        """UniFi network devices (APs, switches, gateways)."""
        return await self._get("stat/device")

    async def get_networks(self) -> list[dict]:
        """Configured networks/VLANs."""
        return await self._get("rest/networkconf")

    async def get_port_stats(self, device_mac: str) -> list[dict]:
        """Per-port stats for a switch."""
        devices = await self.get_devices()
        for d in devices:
            if d.get("mac") == device_mac:
                return d.get("port_table", [])
        return []

    async def download_backup(self, path: str) -> str:
        """Have the Network application write a settings-only backup (.unf) now and save it to `path`.
        Changes no settings. Returns the file name the console gave it."""
        try:
            if not self._logged_in:
                await self.login()
            root = self.base + ("/proxy/network" if self._is_udm else "")
            # days: how much traffic history to include. 0 = settings only
            r = await self._client.post(f"{root}/api/s/{self.site}/cmd/backup", json={"cmd": "backup", "days": 0},
                                        timeout=BACKUP_TIMEOUT)
            r.raise_for_status()
            data = r.json().get("data") or [{}]
            found = _BACKUP_URL.fullmatch(str(data[0].get("url", "")))
            if not found:
                raise UniFiError("UniFi didn't say where its backup file is, so this version may not support it")
            async with self._client.stream("GET", root + found[1], timeout=BACKUP_TIMEOUT) as r:
                r.raise_for_status()
                with open(path, "wb") as fh:
                    async for chunk in r.aiter_bytes():
                        fh.write(chunk)
            return found[1].rsplit("/", 1)[1]
        except httpx.HTTPStatusError as e:
            code = e.response.status_code
            if code in (401, 403, 499):
                raise UniFiError(f"UniFi refused the request ({code}). Making a backup needs an API key, or a local account "
                                 "without two-factor sign-in, that belongs to a full admin (Settings → UniFi)") from None
            raise UniFiError(f"UniFi answered {code} to {e.request.url.path}") from None
        except httpx.HTTPError as e:
            raise UniFiError(f"The connection to UniFi at {self.base} failed: {e or type(e).__name__}") from None
        except ValueError:
            raise UniFiError("UniFi's answer wasn't readable. Check the address and controller type (Settings → UniFi)") from None

    async def close(self):
        if self._client:
            await self._client.aclose()


def from_config() -> Optional[UniFiClient]:
    """A client for the console in Settings → UniFi, or None when there isn't one."""
    uf = read_config().get("unifi", {})
    if not uf.get("url"):
        return None
    return UniFiClient(
        url=uf["url"],
        username=uf.get("username", ""),
        password=decrypt(uf.get("password", "")),
        site=uf.get("site", "default"),
        verify_ssl=uf.get("verify_ssl", False),
        api_key=decrypt(uf.get("api_key", "")),
        controller_type=uf.get("controller_type", "classic"),
    )
