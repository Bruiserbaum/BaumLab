"""
Who may do what. Three kinds of account:

- admin      — is_admin; everything.
- operator   — the default for everyone else; day-to-day changes across BaumLab, plus any
               GRANTABLE areas an admin has switched on for them.
- read-only  — read_only; can look at everything it can see, change nothing. Grants are ignored.

Admin-only areas that hold secrets or export data (Vault, backup keys, mail, user and settings
management) are never grantable: a grant there would hand out the secrets themselves.
"""
from typing import Callable

from fastapi import Depends, HTTPException, Request
from sqlmodel import Session

from ..database import get_session
from ..models.user import User
from .auth import get_current_user

GRANTABLE = {
    "terminal": "Terminal — SSH shells on your machines",
    "docker": "Docker & Stacks — containers, logs, stack deploys",
    "nmap": "Nmap scans",
    "backups": "Backups — jobs, stacks, machines and recovery kits (restores stay admin)",
}
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def grants_of(user: User) -> set[str]:
    return {g for g in (user.grants or "").split(",") if g in GRANTABLE}


def is_read_only(user: User) -> bool:
    return bool(user.read_only) and not user.is_admin


def can_use(user: User, area: str) -> bool:
    if user.is_admin:
        return True
    return not is_read_only(user) and area in grants_of(user)


def require_area(area: str) -> Callable:
    """Dependency for routes that need an admin or a grant for `area`."""
    def dependency(user: User = Depends(get_current_user)) -> User:
        if not can_use(user, area):
            raise HTTPException(status_code=403, detail=f"Needs the {GRANTABLE.get(area, area)} permission — ask an admin")
        return user
    return dependency


def block_read_only_writes(request: Request, session: Session = Depends(get_session)) -> None:
    """Router-level guard: a read-only account can call GET-style routes only.

    Reads are left alone entirely: some are public on purpose (icon images are loaded by <img>
    tags, which can't send a login token), and those must not start asking for one.
    Changes always need a valid login, which is checked here before anything else runs.
    """
    if request.method in SAFE_METHODS:
        return None
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise HTTPException(status_code=401, detail="Not authenticated", headers={"WWW-Authenticate": "Bearer"})
    token = token.strip()
    user = get_current_user(token=token, session=session)
    if is_read_only(user):
        raise HTTPException(status_code=403, detail="Read-only account — changes are turned off")
    return None
