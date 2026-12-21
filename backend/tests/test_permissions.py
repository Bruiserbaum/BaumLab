"""
Who may do what: admins, operators (with and without grants), and read-only accounts, checked
against the real app over HTTP. Also: the set of routes reachable without a login must not grow.
"""
from fastapi.testclient import TestClient
from fastapi.routing import APIRoute
from sqlmodel import Session

from app.database import engine, create_db_and_tables
from app.main import app
from app.models.user import User
from app.services.auth import create_access_token, get_current_user
from app.services.permissions import can_use

client = TestClient(app)


def make_user(name, **fields):
    with Session(engine) as s:
        user = User(username=name, hashed_password="", **fields)
        s.add(user)
        s.commit()
        s.refresh(user)
        return user


def auth(user):
    with Session(engine) as s:
        fresh = s.get(User, user.id)
        return {"Authorization": f"Bearer {create_access_token(fresh)}"}


def setup_module(_):
    create_db_and_tables()
    global ADMIN, OPERATOR, OPERATOR_TERMINAL, VIEWER, VIEWER_WITH_GRANT
    ADMIN = make_user("perm-admin", is_admin=True)
    OPERATOR = make_user("perm-operator")
    OPERATOR_TERMINAL = make_user("perm-op-terminal", grants="terminal")
    VIEWER = make_user("perm-viewer", read_only=True)
    VIEWER_WITH_GRANT = make_user("perm-viewer-grant", read_only=True, grants="terminal,docker")


def test_permission_matrix():
    assert can_use(ADMIN, "terminal") and can_use(ADMIN, "vault")
    assert not can_use(OPERATOR, "terminal")
    assert can_use(OPERATOR_TERMINAL, "terminal") and not can_use(OPERATOR_TERMINAL, "docker")
    assert not can_use(VIEWER, "terminal")
    assert not can_use(VIEWER_WITH_GRANT, "terminal"), "a read-only account ignores its grants"


def test_operator_writes_but_admin_areas_are_closed():
    # Validation runs after the permission check: an empty body is a 422, not a 403, for an operator
    assert client.post("/api/monitors/", json={}, headers=auth(OPERATOR)).status_code == 422
    r = client.get("/api/terminal/hosts", headers=auth(OPERATOR))
    assert r.status_code == 403 and "Terminal" in r.json()["detail"]


def test_terminal_grant_opens_terminal_not_vault():
    r = client.get("/api/terminal/hosts", headers=auth(OPERATOR_TERMINAL))
    assert r.status_code != 403, r.text                 # passes the grant (vault may still be locked: 503)
    assert client.get("/api/vault/", headers=auth(OPERATOR_TERMINAL)).status_code == 403


def test_read_only_reads_but_cannot_change():
    assert client.get("/api/monitors/", headers=auth(VIEWER)).status_code == 200
    r = client.post("/api/monitors/", json={}, headers=auth(VIEWER))
    assert r.status_code == 403 and "Read-only" in r.json()["detail"]
    # a grant does not lift the read-only rule
    r = client.get("/api/terminal/hosts", headers=auth(VIEWER_WITH_GRANT))
    assert r.status_code == 403


def test_writes_need_a_login():
    assert client.post("/api/monitors/", json={}).status_code == 401


def test_admin_is_unaffected():
    assert client.get("/api/monitors/", headers=auth(ADMIN)).status_code == 200


def test_only_admins_change_access(monkeypatch):
    r = client.patch(f"/api/users/{OPERATOR.id}", json={"grants": ["terminal"]}, headers=auth(OPERATOR))
    assert r.status_code == 403                          # not your account
    r = client.patch(f"/api/users/{OPERATOR.id}", json={"read_only": True}, headers=auth(OPERATOR))
    assert r.status_code == 403                          # your own account, but access is admin-only
    r = client.patch(f"/api/users/{OPERATOR.id}", json={"grants": ["terminal", "vault"]}, headers=auth(ADMIN))
    assert r.status_code == 400 and "vault" in r.json()["detail"]   # vault is not grantable
    r = client.patch(f"/api/users/{OPERATOR.id}", json={"grants": ["nmap", "terminal"]}, headers=auth(ADMIN))
    assert r.status_code == 200 and r.json()["grants"] == ["nmap", "terminal"]
    r = client.patch(f"/api/users/{OPERATOR.id}", json={"read_only": True}, headers=auth(ADMIN))
    assert r.json()["read_only"] is True


def test_making_someone_admin_clears_restrictions():
    user = make_user("perm-promote", read_only=True, grants="nmap")
    r = client.patch(f"/api/users/{user.id}", json={"is_admin": True}, headers=auth(ADMIN))
    assert r.status_code == 200
    assert r.json()["read_only"] is False and r.json()["grants"] == []


def test_grantable_list_is_visible_to_any_login():
    r = client.get("/api/users/grantable", headers=auth(VIEWER))
    assert r.status_code == 200
    assert {x["key"] for x in r.json()} == {"terminal", "docker", "nmap", "backups"}


def test_backups_grant_covers_routine_work_only():
    grant_user = make_user("perm-op-backups", grants="backups")
    h = auth(grant_user)
    # routine work
    assert client.get("/api/backups/jobs", headers=h).status_code == 200
    assert client.get("/api/backups/destinations", headers=h).status_code == 200     # secrets are redacted
    assert client.get("/api/backups/runs", headers=h).status_code == 200
    assert client.get("/api/backups/kits", headers=h).status_code != 403
    assert client.get("/api/backups/ssh", headers=h).status_code != 403
    # restores, credentials and exports stay admin-only, even with the grant
    for method, url in [("post", "/api/backups/destinations"), ("get", "/api/backups/passphrase"),
                        ("get", "/api/backups/vault-backup"), ("post", "/api/backups/import"),
                        ("post", "/api/backups/jobs/1/restore"), ("post", "/api/backups/stacks/1/restore"),
                        ("post", "/api/backups/ssh/1/restore"), ("post", "/api/backups/kits/1/restore"),
                        ("get", "/api/backups/ssh/profiles/1/export")]:
        r = client.request(method.upper(), url, json={}, headers=h)
        assert r.status_code == 403 and "Admin" in r.json()["detail"], (method, url, r.status_code, r.text)


def test_no_backups_grant_means_no_backups():
    r = client.get("/api/backups/jobs", headers=auth(OPERATOR))
    assert r.status_code == 403 and "Backups" in r.json()["detail"]


def test_public_routes_unchanged():
    """Only these routes may be reached without a login. Adding one is a deliberate decision."""
    from app.services import auth as auth_mod

    def walks_to_auth(dep):
        return dep.call is auth_mod.get_current_user or any(walks_to_auth(d) for d in dep.dependencies)

    public = {f"{','.join(sorted(r.methods))} {r.path}" for r in app.routes
              if isinstance(r, APIRoute) and not walks_to_auth(r.dependant)}
    assert public == {
        "GET /api/auth/config", "GET /api/auth/header-login", "GET /api/auth/oidc/callback",
        "GET /api/auth/oidc/login", "GET /api/auth/version", "GET /api/health",
        "GET /api/icons/file/{name}", "GET /api/launchpad/public", "GET /api/status/public",
        "POST /api/auth/login", "POST /api/auth/login/mfa",
    }
