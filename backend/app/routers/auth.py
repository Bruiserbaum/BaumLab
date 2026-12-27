import base64
import io
import os
import secrets
import threading
import time
from collections import deque
from datetime import datetime, timedelta
from urllib.parse import quote, urlencode

import httpx
import pyotp
import qrcode
import qrcode.image.svg
from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import RedirectResponse
from jose import jwt as jose_jwt, JWTError
from pydantic import BaseModel
from sqlmodel import Session, select

from ..database import get_session
from ..models.user import User, UserPublic
from ..services import log_collector
from ..services.config_service import PAUSED, decrypt as _decrypt, encrypt as _encrypt
from ..services.auth import (
    verify_password,
    create_access_token,
    create_mfa_token,
    verify_mfa_token,
    get_current_user,
    hash_password,
    JWT_KEY,
    ALGORITHM,
    HEADER_AUTH_ENABLED,
    PROXY_SECRET,
)

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.get("/version")
def version():
    from ..main import APP_VERSION
    try:
        built = open("/app/BUILD_TIME").read().strip()
    except OSError:
        built = None      # running outside the Docker image
    return {"version": APP_VERSION, "built": built, "paused": PAUSED}

# ── OIDC config ───────────────────────────────────────────────────────────────
_OIDC_ENABLED           = os.getenv("OIDC_ENABLED", "false").lower() == "true"
_HEADER_AUTH_ENABLED    = HEADER_AUTH_ENABLED
if _HEADER_AUTH_ENABLED and not PROXY_SECRET:
    print("WARNING: AUTHENTIK_HEADER_AUTH is on without AUTHENTIK_PROXY_SECRET — anyone who can reach "
          "BaumLab's ports directly can log in by forging the X-authentik-username header. "
          "The credential vault stays locked until the secret is set.")
_OIDC_ISSUER        = os.getenv("OIDC_ISSUER", "").rstrip("/") + "/"
_OIDC_CLIENT_ID     = os.getenv("OIDC_CLIENT_ID", "")
_OIDC_CLIENT_SECRET = os.getenv("OIDC_CLIENT_SECRET", "")
_OIDC_REDIRECT_URI  = os.getenv("OIDC_REDIRECT_URI", "")
_OIDC_FRONTEND_URL  = os.getenv("OIDC_FRONTEND_URL", "").rstrip("/")

# ── Roles for Authentik sign-ins ──────────────────────────────────────────────
# BaumLab admins control Docker, the vault and SSH, so signing in through Authentik never makes
# someone an admin by itself: they have to be in SSO_ADMIN_GROUP.
_SSO_ALLOWED_GROUP = os.getenv("SSO_ALLOWED_GROUP", "").strip()
_SSO_ADMIN_GROUP   = os.getenv("SSO_ADMIN_GROUP", "").strip()


def _sso_allowed(groups: set[str]) -> bool:
    return not _SSO_ALLOWED_GROUP or bool(groups & {_SSO_ALLOWED_GROUP, _SSO_ADMIN_GROUP} - {""})


def _apply_sso_role(user: User, groups: set[str]) -> bool:
    """Give an SSO-only account the role its Authentik groups say. Returns True if that changed it.
    Without SSO_ADMIN_GROUP roles are managed on the Users page. Accounts with a password (such as
    the initial admin) are never touched, so a group mistake can't take away the way back in."""
    if not _SSO_ADMIN_GROUP or user.hashed_password:
        return False
    is_admin = _SSO_ADMIN_GROUP in groups
    changed = bool(user.is_admin) != is_admin
    user.is_admin = is_admin
    return changed


def _sso_refused(username: str, request: Request):
    ip = _client_ip(request)
    log_collector.security("login-failed", f"SSO sign-in refused for {username!r} from {ip}: "
                           f"not in the Authentik group {_SSO_ALLOWED_GROUP!r}", ip)


_oidc_discovery: dict = {}


def _get_oidc_discovery() -> dict:
    global _oidc_discovery
    if _oidc_discovery:
        return _oidc_discovery
    url = _OIDC_ISSUER + ".well-known/openid-configuration"
    resp = httpx.get(url, timeout=10)
    resp.raise_for_status()
    _oidc_discovery = resp.json()
    return _oidc_discovery


# ── Brute-force throttle ──────────────────────────────────────────────────────
# Failed attempts per client IP and per username, in a sliding window. In memory: it resets
# on restart, which is fine for slowing down guessing. Behind the UI's nginx the client IP
# arrives as X-Real-IP; the API port reached directly reports the peer address.
FAIL_WINDOW = 15 * 60
FAIL_LIMIT_IP = 20        # any usernames, from one address
FAIL_LIMIT_USER = 10      # one username, from anywhere
_fails: dict[str, deque] = {}
_fails_lock = threading.Lock()
# Checked when the username doesn't exist, so a miss takes as long as a wrong password
_DUMMY_HASH = hash_password(secrets.token_urlsafe(16))


def _client_ip(request: Request) -> str:
    return (request.headers.get("x-real-ip") or (request.client.host if request.client else "") or "?").strip()


def _recent(key: str, now: float) -> deque:
    q = _fails.setdefault(key, deque())
    while q and now - q[0] > FAIL_WINDOW:
        q.popleft()
    return q


def _throttle(*keys_limits: tuple[str, int]):
    now = time.monotonic()
    with _fails_lock:
        for key, limit in keys_limits:
            q = _recent(key, now)
            if len(q) >= limit:
                wait = int(FAIL_WINDOW - (now - q[0])) + 1
                raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                                    detail=f"Too many failed attempts — try again in {max(1, wait // 60)} min",
                                    headers={"Retry-After": str(wait)})


def _record_failure(*keys: str):
    now = time.monotonic()
    with _fails_lock:
        for key in keys:
            _recent(key, now).append(now)
        if len(_fails) > 10_000:      # don't let a spray of usernames grow this forever
            for k in [k for k, q in _fails.items() if not q or now - q[-1] > FAIL_WINDOW]:
                del _fails[k]


def _clear_failures(*keys: str):
    with _fails_lock:
        for key in keys:
            _fails.pop(key, None)


def _password_ok(user, password: str) -> bool:
    # SSO / header-login accounts have no password (""), which passlib can't even parse
    if not user or not user.hashed_password:
        verify_password(password, _DUMMY_HASH)
        return False
    try:
        return verify_password(password, user.hashed_password)
    except ValueError:
        return False


# ── Login ─────────────────────────────────────────────────────────────────────

class LoginRequest(BaseModel):
    username: str
    password: str


@router.post("/login")
def login(body: LoginRequest, request: Request, session: Session = Depends(get_session)):
    # Strip whitespace so copy-paste from Portainer / password managers can't break auth
    username = body.username.strip()
    password = body.password.strip()
    ip = _client_ip(request)
    ip_key, user_key = f"ip:{ip}", f"user:{username.lower()}"
    try:
        _throttle((ip_key, FAIL_LIMIT_IP), (user_key, FAIL_LIMIT_USER))
    except HTTPException:
        log_collector.security("login-locked", f"Sign-in refused (too many failures): {username!r} from {ip}", ip, 3)
        raise

    user = session.exec(select(User).where(User.username == username)).first()
    if not _password_ok(user, password):
        _record_failure(ip_key, user_key)
        log_collector.security("login-failed", f"Failed sign-in for {username!r} from {ip}"
                               + ("" if user else " (no such user)"), ip)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect username or password",
        )
    _clear_failures(user_key)
    log_collector.security("login", f"{user.username} signed in from {ip}"
                           + (" (2FA code next)" if user.totp_enabled else ""), ip, 5)

    if user.totp_enabled:
        return {"mfa_required": True, "mfa_token": create_mfa_token(user.id)}

    return {"access_token": create_access_token(user), "token_type": "bearer"}


class MfaLoginRequest(BaseModel):
    mfa_token: str
    code: str


@router.post("/login/mfa")
def login_mfa(body: MfaLoginRequest, request: Request, session: Session = Depends(get_session)):
    user_id = verify_mfa_token(body.mfa_token)
    # A 6-digit code falls to guessing without a limit; the password was already right here
    ip = _client_ip(request)
    ip_key, mfa_key = f"ip:{ip}", f"mfa:{user_id}"
    try:
        _throttle((ip_key, FAIL_LIMIT_IP), (mfa_key, 5))
    except HTTPException:
        log_collector.security("login-locked", f"2FA refused (too many wrong codes) for user #{user_id} from {ip}", ip, 3)
        raise
    user = session.get(User, user_id)
    if not user or not user.totp_enabled or not user.totp_secret:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid MFA state")

    totp = pyotp.TOTP(_decrypt(user.totp_secret))
    if not totp.verify(body.code.strip(), valid_window=1):
        _record_failure(ip_key, mfa_key)
        log_collector.security("login-failed", f"Wrong 2FA code for {user.username} from {ip}", ip)
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid authentication code")
    _clear_failures(mfa_key)

    return {"access_token": create_access_token(user), "token_type": "bearer"}


# ── Current user ──────────────────────────────────────────────────────────────

@router.post("/logout-all")
def logout_all(current_user: User = Depends(get_current_user), session: Session = Depends(get_session)):
    """End every session of this account, on every device (this one too)."""
    current_user.token_version = (current_user.token_version or 0) + 1
    session.add(current_user)
    session.commit()
    return {"ok": True}


@router.get("/me", response_model=UserPublic)
def me(current_user: User = Depends(get_current_user)):
    return current_user


# ── MFA setup / management ────────────────────────────────────────────────────

@router.get("/mfa/setup")
def mfa_setup(current_user: User = Depends(get_current_user)):
    """Generate a fresh TOTP secret + QR code. User must confirm with /mfa/enable."""
    secret = pyotp.random_base32()
    uri = pyotp.TOTP(secret).provisioning_uri(
        name=current_user.username, issuer_name="BaumLab"
    )
    img = qrcode.make(uri, image_factory=qrcode.image.svg.SvgPathImage)
    buf = io.BytesIO()
    img.save(buf)
    qr_b64 = base64.b64encode(buf.getvalue()).decode()
    return {
        "secret": secret,
        "uri": uri,
        "qr": f"data:image/svg+xml;base64,{qr_b64}",
    }


class MfaEnableRequest(BaseModel):
    secret: str
    code: str


@router.post("/mfa/enable")
def mfa_enable(
    body: MfaEnableRequest,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    """Verify the TOTP code against the provided secret, then persist and enable MFA."""
    totp = pyotp.TOTP(body.secret)
    if not totp.verify(body.code.strip(), valid_window=1):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid code — check your authenticator app and try again",
        )
    current_user.totp_secret  = _encrypt(body.secret)
    current_user.totp_enabled = True
    session.add(current_user)
    session.commit()
    return {"status": "mfa_enabled"}


class MfaDisableRequest(BaseModel):
    password: str


@router.post("/mfa/disable")
def mfa_disable(
    body: MfaDisableRequest,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    """Require password confirmation before disabling MFA."""
    if not _password_ok(current_user, body.password.strip()):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Incorrect password")
    current_user.totp_secret  = None
    current_user.totp_enabled = False
    session.add(current_user)
    session.commit()
    return {"status": "mfa_disabled"}


# ── OIDC / Authentik SSO ──────────────────────────────────────────────────────

@router.get("/config")
def auth_config():
    """Public endpoint — returns which auth methods are available."""
    return {"oidc_enabled": _OIDC_ENABLED, "header_auth_enabled": _HEADER_AUTH_ENABLED}


@router.get("/header-login")
def header_login(request: Request, session: Session = Depends(get_session)):
    """Called by the frontend on page load when Authentik forward auth is active.
    Reads the X-authentik-username header injected by NPM and issues a local JWT,
    creating a user account on first visit. Requires AUTHENTIK_HEADER_AUTH=true."""
    if not _HEADER_AUTH_ENABLED:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Header auth is not enabled")
    if PROXY_SECRET and not secrets.compare_digest(
        request.headers.get("X-BaumLab-Proxy-Secret", "").encode(), PROXY_SECRET.encode()
    ):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Request did not come through the trusted proxy")
    username = request.headers.get("X-authentik-username", "").strip()
    if not username:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="No Authentik header present")
    # Authentik sends group names separated by "|"
    groups = {g.strip() for g in request.headers.get("X-authentik-groups", "").split("|") if g.strip()}
    if not _sso_allowed(groups):
        _sso_refused(username, request)
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Your Authentik account isn't allowed to use BaumLab")
    user = session.exec(select(User).where(User.username == username)).first()
    is_new = user is None
    if is_new:
        user = User(username=username, hashed_password="")
    if _apply_sso_role(user, groups) or is_new:
        session.add(user)
        session.commit()
        session.refresh(user)
    return {"access_token": create_access_token(user), "token_type": "bearer"}


@router.get("/oidc/login")
def oidc_login():
    """Redirect the browser to Authentik's authorization endpoint."""
    if not _OIDC_ENABLED:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="OIDC is not enabled")
    # Short-lived state JWT for CSRF protection
    expire = datetime.utcnow() + timedelta(minutes=10)
    state = jose_jwt.encode(
        {"nonce": secrets.token_urlsafe(16), "exp": expire},
        JWT_KEY, algorithm=ALGORITHM,
    )
    discovery = _get_oidc_discovery()
    params = urlencode({
        "response_type": "code",
        "client_id": _OIDC_CLIENT_ID,
        "redirect_uri": _OIDC_REDIRECT_URI,
        "scope": "openid profile email",
        "state": state,
    })
    return RedirectResponse(f"{discovery['authorization_endpoint']}?{params}", status_code=302)


@router.get("/oidc/callback")
def oidc_callback(
    request: Request,
    code: str = None,
    state: str = None,
    error: str = None,
    session: Session = Depends(get_session),
):
    """Authentik redirects here after login. Exchange code, find/create user, issue JWT."""
    base = _OIDC_FRONTEND_URL  # e.g. "" (same origin) or "http://server:3100"

    if error:
        return RedirectResponse(f"{base}/?oidc_error={quote(error[:100], safe='')}")
    if not code or not state:
        return RedirectResponse(f"{base}/?oidc_error=missing_params")

    # Verify CSRF state
    try:
        jose_jwt.decode(state, JWT_KEY, algorithms=[ALGORITHM])
    except JWTError:
        return RedirectResponse(f"{base}/?oidc_error=invalid_state")

    # Exchange code for tokens + fetch userinfo
    try:
        discovery = _get_oidc_discovery()
        with httpx.Client(timeout=10) as client:
            token_resp = client.post(
                discovery["token_endpoint"],
                data={
                    "grant_type": "authorization_code",
                    "code": code,
                    "redirect_uri": _OIDC_REDIRECT_URI,
                    "client_id": _OIDC_CLIENT_ID,
                    "client_secret": _OIDC_CLIENT_SECRET,
                },
            )
            token_resp.raise_for_status()
            access_token = token_resp.json()["access_token"]

            userinfo_resp = client.get(
                discovery["userinfo_endpoint"],
                headers={"Authorization": f"Bearer {access_token}"},
            )
            userinfo_resp.raise_for_status()
            userinfo = userinfo_resp.json()
    except Exception:
        return RedirectResponse(f"{base}/?oidc_error=token_exchange_failed")

    sub = userinfo.get("sub")
    if not sub:
        return RedirectResponse(f"{base}/?oidc_error=no_sub")

    # "groups" comes with Authentik's default `profile` scope
    claimed = userinfo.get("groups")
    groups = {str(g) for g in claimed} if isinstance(claimed, list) else set()
    if not _sso_allowed(groups):
        _sso_refused(str(userinfo.get("preferred_username") or sub), request)
        return RedirectResponse(f"{base}/?oidc_error=not_allowed_to_use_BaumLab")

    # Find or create local user
    user = session.exec(select(User).where(User.oidc_sub == sub)).first()
    is_new = user is None
    if is_new:
        preferred = userinfo.get("preferred_username") or userinfo.get("email") or sub
        username = preferred
        counter = 1
        while session.exec(select(User).where(User.username == username)).first():
            username = f"{preferred}_{counter}"
            counter += 1
        user = User(username=username, hashed_password="", oidc_sub=sub)
    if _apply_sso_role(user, groups) or is_new:
        session.add(user)
        session.commit()
        session.refresh(user)

    local_token = create_access_token(user)
    # In the fragment: browsers don't send it to servers, proxies' access logs or Referer headers
    return RedirectResponse(f"{base}/#token={local_token}", status_code=302)
