"""
Downloads page: the latest Windows installers of the BaumLab Suite and every app it manages.

The app list mirrors BaumLabSuite/BaumLabSuite/AppCatalog.cs. Installers are picked the same
way the Suite picks them (a "Setup" .exe asset). Releases come from the public GitHub API,
unauthenticated (60 requests/hour per IP), so answers are cached for 15 minutes.
"""
import asyncio
import time

import httpx

OWNER = "Bruiserbaum"

SUITE = {
    "name": "BaumLab Suite",
    "repo": "BaumLab",
    # BaumLab's own releases share the repo; the Suite's are tagged suite-vX.Y.Z
    "tag_prefix": "suite-",
    "description": "One installer that installs and keeps every Baum app up to date. It checks GitHub "
                   "for each app's latest release, detects what is already installed and updates your "
                   "selection silently.",
}

APPS = [
    {"name": "BaumDash", "repo": "BaumDash",
     "description": "Ultrawide desktop dashboard — audio mixer, media, Discord, system stats"},
    {"name": "BaumLaunch", "repo": "BaumLaunch",
     "description": "WinGet GUI package manager with system tray updater and curated app catalog"},
    {"name": "BaumAdminTool", "repo": "BaumAdminTool",
     "description": "Windows admin utility — system info, process monitor, RoboCopy backup, event logs"},
    {"name": "BaumSecure", "repo": "BaumSecure",
     "description": "Homelab security analyzer — scans external attack surface and flags misconfigurations"},
    {"name": "BaumScriptCodex", "repo": "BaumScriptCodex",
     "description": "Script library for IT admins — store, search, and copy PowerShell/Bash/Batch scripts"},
    {"name": "BaumKeyGenerator", "repo": "BaumKeyGenerator",
     "description": "Secret key generator — hex, base64, JWT, database passwords, Vaultwarden tokens"},
    {"name": "BaumConfigure", "repo": "BaumConfigure",
     "description": "Turing Pi 2 node configurator — cloud-init images, hostname/users/SSH keys, flash via BMC"},
]

CACHE_SECONDS = 15 * 60
MIN_REFRESH_SECONDS = 60      # a forced refresh still can't hammer GitHub
_cache: dict = {"at": 0.0, "data": None}
_lock = asyncio.Lock()


def _installer(assets: list[dict]) -> dict | None:
    pick = next((a for a in assets if "setup" in a["name"].lower() and a["name"].lower().endswith(".exe")), None)
    pick = pick or next((a for a in assets if a["name"].lower().endswith((".exe", ".msi", ".zip"))), None)
    return _asset(pick) if pick else None


def _asset(a: dict) -> dict:
    return {"name": a["name"], "url": a["browser_download_url"], "size": a.get("size"),
            "downloads": a.get("download_count"), "sha256": (a.get("digest") or "").removeprefix("sha256:") or None}


def _release(app: dict, rel: dict | None, error: str | None = None) -> dict:
    out = {**{k: app[k] for k in ("name", "repo", "description")},
           "repo_url": f"https://github.com/{OWNER}/{app['repo']}",
           "version": None, "published_at": None, "release_url": None, "notes": "",
           "installer": None, "assets": [], "error": error}
    if rel:
        tag = rel.get("tag_name") or ""
        assets = rel.get("assets") or []
        out.update(
            version=tag.removeprefix(app.get("tag_prefix", "")).lstrip("v") or None,
            published_at=rel.get("published_at"),
            release_url=rel.get("html_url"),
            notes=(rel.get("body") or "")[:4000],
            installer=_installer(assets),
            assets=[_asset(a) for a in assets],
        )
    return out


async def _fetch(client: httpx.AsyncClient, app: dict) -> dict:
    base = f"https://api.github.com/repos/{OWNER}/{app['repo']}/releases"
    try:
        prefix = app.get("tag_prefix")
        if prefix:
            r = await client.get(base, params={"per_page": 50})
        else:
            r = await client.get(f"{base}/latest")
        if r.status_code == 404:
            return _release(app, None, "No published release yet")
        if r.status_code == 403 and r.headers.get("x-ratelimit-remaining") == "0":
            return _release(app, None, "GitHub rate limit reached — try again later")
        if r.status_code >= 400:
            return _release(app, None, f"GitHub returned HTTP {r.status_code}")
        if prefix:
            rel = next((x for x in r.json() if not x.get("draft") and not x.get("prerelease")
                        and (x.get("tag_name") or "").startswith(prefix)), None)
            return _release(app, rel, None if rel else "No published release yet")
        return _release(app, r.json())
    except httpx.HTTPError as e:
        return _release(app, None, f"Could not reach GitHub: {e.__class__.__name__}")
    except (ValueError, KeyError, TypeError):
        return _release(app, None, "GitHub sent an unexpected answer")


async def catalog(refresh: bool = False) -> dict:
    async with _lock:
        age = time.monotonic() - _cache["at"]
        stale = _cache["data"] is None or age > CACHE_SECONDS or (refresh and age > MIN_REFRESH_SECONDS)
        if stale:
            async with httpx.AsyncClient(timeout=15, follow_redirects=True, headers={
                "Accept": "application/vnd.github+json", "User-Agent": "BaumLab-downloads",
            }) as client:
                results = await asyncio.gather(*(_fetch(client, a) for a in [SUITE, *APPS]))
            fresh = {"suite": results[0], "apps": list(results[1:]), "checked_at": time.time()}
            # Keep the last good answer for anything that failed this time
            if _cache["data"]:
                old = {x["repo"] + x["name"]: x for x in [_cache["data"]["suite"], *_cache["data"]["apps"]]}
                patch = lambda x: (old.get(x["repo"] + x["name"]) or x) if x["error"] and not x["version"] else x
                fresh["suite"] = patch(fresh["suite"])
                fresh["apps"] = [patch(x) for x in fresh["apps"]]
            _cache.update(at=time.monotonic(), data=fresh)
        return _cache["data"]
