"""Portainer stacks: list them across every connection, read their environment variables and
compose file, and redeploy them.

Uses the same Portainer connections (URL + API key) as the Docker page. A redeploy runs as a
background job so it survives the page being closed, and so redeploying BaumLab's own stack
(which recreates this container mid-request) isn't reported as a failure.
"""
import asyncio
from datetime import datetime
from typing import Optional

import httpx

from .config_service import decrypt, read_config

STACK_TYPES = {1: "swarm", 2: "compose", 3: "kubernetes"}
STACK_STATUS = {1: "active", 2: "inactive"}
REDEPLOY_TIMEOUT = httpx.Timeout(900, connect=15)   # image pulls can take a while

_jobs: dict[str, dict] = {}      # "connection:stack_id" → redeploy job state
_tasks: set = set()              # keep references so jobs aren't garbage-collected


class StackError(Exception):
    pass


def _connections() -> list[dict]:
    return [c for c in read_config().get("portainer", {}).get("connections", []) if c.get("enabled", True)]


def _conn(name: str) -> tuple[str, dict]:
    conn = next((c for c in _connections() if c.get("name") == name), None)
    if not conn:
        raise StackError(f"Portainer connection '{name}' not found or disabled (Docker page → connections)")
    key = decrypt(conn.get("api_key", ""))
    return conn["url"].rstrip("/"), ({"X-API-Key": key} if key else {})


def _check(r: httpx.Response, what: str):
    if r.status_code < 400:
        return
    try:
        body = r.json()
        msg = body.get("message") or body.get("details") or r.text
    except Exception:
        msg = r.text
    if r.status_code in (401, 403):
        msg = f"{msg} — the API key can't do this (it needs a user with access to the stack's environment)"
    raise StackError(f"{what}: Portainer returned HTTP {r.status_code}: {str(msg)[:300]}")


def _client(headers: dict, timeout=20) -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=timeout, verify=False, headers=headers)


def _self_stack() -> tuple[str, Optional[int]]:
    """The stack BaumLab itself runs in, as configured in Settings → Updates."""
    u = read_config().get("updates", {})
    return u.get("portainer_connection", ""), u.get("stack_id")


def _job_key(connection: str, stack_id: int) -> str:
    return f"{connection}:{stack_id}"


def _ts(v) -> Optional[str]:
    try:
        return datetime.utcfromtimestamp(int(v)).isoformat() if v else None
    except (TypeError, ValueError):
        return None


def _project(labels: dict) -> str:
    return (labels.get("com.docker.compose.project") or labels.get("com.docker.stack.namespace") or "").lower()


async def _containers_by_project(client: httpx.AsyncClient, base: str, endpoint_id: int) -> dict[str, list[dict]]:
    r = await client.get(f"{base}/api/endpoints/{endpoint_id}/docker/containers/json", params={"all": 1})
    _check(r, "List containers")
    out: dict[str, list[dict]] = {}
    for c in r.json() or []:
        project = _project(c.get("Labels") or {})
        if not project:
            continue
        names = c.get("Names") or []
        out.setdefault(project, []).append({
            "name": names[0].lstrip("/") if names else (c.get("Id") or "")[:12],
            "service": (c.get("Labels") or {}).get("com.docker.compose.service", ""),
            "image": c.get("Image", ""),
            "state": (c.get("State") or "unknown").lower(),
            "status": c.get("Status", ""),
        })
    return out


def _stack_out(connection: str, s: dict, endpoint_names: dict, containers: Optional[list]) -> dict:
    git = s.get("GitConfig") or {}
    self_conn, self_id = _self_stack()
    sid = s.get("Id")
    return {
        "connection": connection,
        "id": sid,
        "name": s.get("Name"),
        "endpoint_id": s.get("EndpointId"),
        "endpoint_name": endpoint_names.get(s.get("EndpointId"), f"Environment {s.get('EndpointId')}"),
        "type": STACK_TYPES.get(s.get("Type"), "unknown"),
        "status": STACK_STATUS.get(s.get("Status"), "unknown"),
        "source": "git" if git else "editor",
        "git_url": git.get("URL"),
        "reference": git.get("ReferenceName"),
        "compose_path": git.get("ConfigFilePath") or s.get("EntryPoint"),
        "auto_update": bool(s.get("AutoUpdate") and (s["AutoUpdate"].get("Interval") or s["AutoUpdate"].get("Webhook"))),
        "env_count": len(s.get("Env") or []),
        "created_at": _ts(s.get("CreationDate")),
        "updated_at": _ts(s.get("UpdateDate")),
        "updated_by": s.get("UpdatedBy") or s.get("CreatedBy"),
        "containers": None if containers is None else {
            "total": len(containers), "running": sum(1 for c in containers if c["state"] == "running")},
        "is_self": connection == self_conn and self_id is not None and str(sid) == str(self_id),
        "job": _jobs.get(_job_key(connection, sid)),
    }


async def list_stacks() -> dict:
    """Every stack on every enabled connection. A connection that fails is reported, not fatal."""
    stacks, errors = [], []
    for conn in _connections():
        name = conn.get("name")
        try:
            base, headers = _conn(name)
            async with _client(headers) as client:
                r = await client.get(f"{base}/api/endpoints")
                _check(r, "List environments")
                endpoint_names = {e.get("Id"): e.get("Name") for e in r.json() or []}
                r = await client.get(f"{base}/api/stacks")
                _check(r, "List stacks")
                raw = r.json() or []
                by_endpoint: dict[int, Optional[dict]] = {}
                for ep in {s.get("EndpointId") for s in raw}:
                    try:
                        by_endpoint[ep] = await _containers_by_project(client, base, ep)
                    except Exception:
                        by_endpoint[ep] = None       # environment offline: counts unknown
                for s in raw:
                    projects = by_endpoint.get(s.get("EndpointId"))
                    containers = None if projects is None else projects.get((s.get("Name") or "").lower(), [])
                    stacks.append(_stack_out(name, s, endpoint_names, containers))
        except StackError as e:
            errors.append(f"{name}: {e}")
        except httpx.HTTPError as e:
            errors.append(f"{name}: could not reach Portainer ({e.__class__.__name__}: {e})")
        except Exception as e:   # unexpected reply shape — report it, keep the other connections
            errors.append(f"{name}: {e.__class__.__name__}: {e}")
    stacks.sort(key=lambda s: ((s["name"] or "").lower(), s["connection"]))
    return {"stacks": stacks, "errors": errors}


async def stack_detail(connection: str, stack_id: int) -> dict:
    """One stack with its environment variables, compose file and containers."""
    base, headers = _conn(connection)
    try:
        async with _client(headers) as client:
            r = await client.get(f"{base}/api/stacks/{stack_id}")
            _check(r, "Read stack")
            s = r.json()
            r = await client.get(f"{base}/api/endpoints/{s.get('EndpointId')}")
            endpoint_names = {s.get("EndpointId"): r.json().get("Name")} if r.status_code < 400 else {}
            compose, compose_error = None, None
            r = await client.get(f"{base}/api/stacks/{stack_id}/file")
            if r.status_code < 400:
                compose = r.json().get("StackFileContent", "")
            else:
                compose_error = f"Portainer returned HTTP {r.status_code}"
            try:
                containers = (await _containers_by_project(client, base, s.get("EndpointId"))).get((s.get("Name") or "").lower(), [])
            except Exception:
                containers = None
    except httpx.HTTPError as e:
        raise StackError(f"Could not reach Portainer: {e}") from e

    out = _stack_out(connection, s, endpoint_names, containers)
    out["env"] = [{"name": e.get("name", ""), "value": e.get("value", "")} for e in (s.get("Env") or [])]
    out["compose"] = compose
    out["compose_error"] = compose_error
    out["container_list"] = containers
    return out


# ── Redeploy ───────────────────────────────────────────────────────────────────

def jobs() -> list[dict]:
    return [{"key": k, **v} for k, v in _jobs.items()]


async def start_redeploy(connection: str, stack_id: int, pull_image: bool, prune: bool) -> dict:
    """Validate and start a redeploy in the background. Returns the job."""
    key = _job_key(connection, stack_id)
    if (_jobs.get(key) or {}).get("state") == "running":
        raise StackError("That stack is already being redeployed")
    base, headers = _conn(connection)
    try:
        async with _client(headers) as client:
            r = await client.get(f"{base}/api/stacks/{stack_id}")
            _check(r, "Read stack")
            s = r.json()
            git = s.get("GitConfig")
            if STACK_TYPES.get(s.get("Type")) == "kubernetes":
                raise StackError("Kubernetes stacks can't be redeployed from here")
            if STACK_STATUS.get(s.get("Status")) == "inactive":
                raise StackError("The stack is stopped — start it in Portainer first")
            env = s.get("Env") or []     # must be sent back: omitting it wipes the stack's variables
            if git:
                auth = git.get("Authentication") or {}
                path = f"/api/stacks/{stack_id}/git/redeploy"
                payload = {
                    "RepositoryReferenceName": git.get("ReferenceName") or "",
                    "RepositoryAuthentication": bool(auth),
                    "RepositoryUsername": auth.get("Username", ""),
                    "RepositoryPassword": "",          # blank = Portainer keeps the stored password
                    "Env": env, "Prune": prune, "PullImage": pull_image,
                }
            else:
                r = await client.get(f"{base}/api/stacks/{stack_id}/file")
                _check(r, "Read compose file")
                path = f"/api/stacks/{stack_id}"
                payload = {"StackFileContent": r.json().get("StackFileContent", ""),
                           "Env": env, "Prune": prune, "PullImage": pull_image}
    except httpx.HTTPError as e:
        raise StackError(f"Could not reach Portainer: {e}") from e

    self_conn, self_id = _self_stack()
    is_self = connection == self_conn and self_id is not None and str(stack_id) == str(self_id)
    job = {"connection": connection, "stack_id": stack_id, "name": s.get("Name"), "state": "running",
           "source": "git" if git else "editor", "pull_image": pull_image, "prune": prune,
           "started_at": datetime.utcnow().isoformat(), "finished_at": None, "error": None, "is_self": is_self}
    _jobs[key] = job
    task = asyncio.create_task(_redeploy(job, base, headers, path, s.get("EndpointId"), payload))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
    return job


async def _redeploy(job: dict, base: str, headers: dict, path: str, endpoint_id: int, payload: dict):
    try:
        async with _client(headers, REDEPLOY_TIMEOUT) as client:
            r = await client.put(f"{base}{path}", params={"endpointId": endpoint_id}, json=payload)
        _check(r, "Redeploy")
        job.update(state="done")
        print(f"Stacks: redeployed '{job['name']}' on {job['connection']}")
    except StackError as e:
        job.update(state="failed", error=str(e))
        print(f"Stacks: redeploy of '{job['name']}' failed: {e}")
    except httpx.HTTPError as e:
        if job["is_self"]:
            # Expected: Portainer recreated this container mid-request; the new one starts fresh
            print(f"Stacks: lost Portainer mid-redeploy of BaumLab's own stack ({e}) — restarting")
            return
        job.update(state="failed", error=f"Lost the connection to Portainer during the redeploy ({e.__class__.__name__}). "
                                         "It may still have finished — check the stack in a minute.")
    finally:
        job["finished_at"] = datetime.utcnow().isoformat()
