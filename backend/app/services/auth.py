import os
from datetime import datetime, timedelta
from typing import Optional

from fastapi import Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from jose import JWTError, jwt
from passlib.context import CryptContext
from sqlmodel import Session, select

from ..database import get_session
from ..models.user import User

# ── Config ─────────────────────────────────────────────────────────────────────
# SECRET_KEY also derives the encryption keys for stored credentials (config_service, vault),
# so its value is used exactly as given — changing how it is read would make them undecryptable.
SECRET_KEY = os.getenv("SECRET_KEY", "change-me-in-production")
ALGORITHM = "HS256"
TOKEN_EXPIRE_HOURS = int(os.getenv("TOKEN_EXPIRE_HOURS", "8"))
DEFAULT_SECRET_KEY = SECRET_KEY == "change-me-in-production"
# Compose passes "SECRET_KEY=" when it is unset, which reads as "" rather than the default
WEAK_SECRET_KEY = DEFAULT_SECRET_KEY or len(SECRET_KEY.strip()) < 16


def _signing_key() -> str:
    """Key that signs login tokens. A weak SECRET_KEY would let anyone forge an admin token
    (the default is public, and "" signs as well as anything), so in that case tokens are
    signed with a random key kept in the data folder instead. Sign-ins then survive restarts,
    and nothing that is encrypted changes."""
    if not WEAK_SECRET_KEY:
        return SECRET_KEY
    path = os.path.join(os.getenv("BAUMLAB_DATA_DIR", "data"), ".token_signing_key")
    try:
        with open(path) as fh:
            key = fh.read().strip()
        if len(key) >= 32:
            return key
    except OSError:
        pass
    import secrets as _secrets
    key = _secrets.token_urlsafe(48)
    try:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as fh:
            fh.write(key)
    except OSError as e:
        print(f"WARNING: could not save the token signing key ({e}) — sign-ins won't survive a restart")
    print("WARNING: SECRET_KEY is unset, the default or under 16 characters. Login tokens are signed with a "
          "generated key instead, but stored credentials are still encrypted with SECRET_KEY. Set a long random "
          "SECRET_KEY (and VAULT_KEY) — see README → Credential Vault before changing it on an existing install.")
    return key


JWT_KEY = _signing_key()

# Authentik forward-auth header login. The proxy secret proves a request really came
# through NPM — without it, anyone who can reach the UI/API ports can forge the header.
HEADER_AUTH_ENABLED = os.getenv("AUTHENTIK_HEADER_AUTH", "false").lower() == "true"
PROXY_SECRET = os.getenv("AUTHENTIK_PROXY_SECRET", "").strip()

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/auth/login")


# ── Password helpers ───────────────────────────────────────────────────────────
def hash_password(password: str) -> str:
    return pwd_context.hash(password)


def verify_password(plain: str, hashed: str) -> bool:
    return pwd_context.verify(plain, hashed)


# ── JWT helpers ────────────────────────────────────────────────────────────────
def create_access_token(user: User) -> str:
    """Login token. `ver` must match the user's token_version, so bumping that ends every
    session issued before (password change, "sign out everywhere")."""
    expire = datetime.utcnow() + timedelta(hours=TOKEN_EXPIRE_HOURS)
    return jwt.encode({"sub": str(user.id), "ver": user.token_version or 0, "exp": expire}, JWT_KEY, algorithm=ALGORITHM)


def create_mfa_token(user_id: int) -> str:
    """Short-lived (5 min) token issued after password check when MFA is required."""
    expire = datetime.utcnow() + timedelta(minutes=5)
    return jwt.encode({"mfa_pending": str(user_id), "exp": expire}, JWT_KEY, algorithm=ALGORITHM)


def verify_mfa_token(token: str) -> int:
    """Validate a pending-MFA token and return the user_id."""
    try:
        payload = jwt.decode(token, JWT_KEY, algorithms=[ALGORITHM])
        user_id = payload.get("mfa_pending")
        if user_id is None:
            raise JWTError("not an mfa token")
        return int(user_id)
    except (JWTError, ValueError):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired MFA token",
        )


# ── FastAPI dependencies ───────────────────────────────────────────────────────
def get_current_user(
    token: str = Depends(oauth2_scheme),
    session: Session = Depends(get_session),
) -> User:
    credentials_exc = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid or expired token",
        headers={"WWW-Authenticate": "Bearer"},
    )
    try:
        payload = jwt.decode(token, JWT_KEY, algorithms=[ALGORITHM])
        user_id: Optional[str] = payload.get("sub")
        if user_id is None:
            raise credentials_exc
    except JWTError:
        raise credentials_exc

    user = session.get(User, int(user_id))
    if user is None or payload.get("ver", 0) != (user.token_version or 0):
        raise credentials_exc
    return user


_usernames: dict[int, str] = {}


def username_from_token(token: str) -> Optional[str]:
    """Who a bearer token belongs to, for the activity log. None if the token isn't valid."""
    try:
        user_id = int(jwt.decode(token, JWT_KEY, algorithms=[ALGORITHM])["sub"])
    except (JWTError, KeyError, TypeError, ValueError):
        return None
    if user_id not in _usernames:
        from ..database import engine
        with Session(engine) as session:
            user = session.get(User, user_id)
        if user is None:
            return None
        _usernames[user_id] = user.username
    return _usernames[user_id]


def require_admin(current_user: User = Depends(get_current_user)) -> User:
    if not current_user.is_admin:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admin access required")
    return current_user
