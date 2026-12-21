from typing import Optional
from datetime import datetime
from sqlmodel import SQLModel, Field
from pydantic import BaseModel, field_validator


def _clean_password(v: Optional[str]) -> Optional[str]:
    # Login strips surrounding whitespace, so a password saved with it could never be used
    if v is None:
        return v
    v = v.strip()
    if len(v) < 8:
        raise ValueError("Password must be at least 8 characters")
    if len(v.encode()) > 72:
        raise ValueError("Password must be at most 72 bytes (bcrypt ignores the rest)")
    return v


def _clean_username(v: Optional[str]) -> Optional[str]:
    if v is None:
        return v
    v = v.strip()
    if not 1 <= len(v) <= 64:
        raise ValueError("Username must be 1–64 characters")
    return v


class User(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    username: str = Field(unique=True, index=True)
    hashed_password: str
    is_admin: bool = Field(default=False)
    created_at: datetime = Field(default_factory=datetime.utcnow)
    totp_secret: Optional[str] = Field(default=None)   # encrypted (config_service); older rows plain
    totp_enabled: bool = Field(default=False)
    oidc_sub: Optional[str] = Field(default=None, index=True)
    token_version: int = Field(default=0)    # bumped to end every existing session (password change, sign out everywhere)
    read_only: bool = Field(default=False)   # look, don't change (ignored for admins)
    grants: str = Field(default="")          # comma-separated GRANTABLE areas, for non-admins (services/permissions.py)


def _split_grants(v):
    if isinstance(v, str):
        return sorted({g.strip() for g in v.split(",") if g.strip()})
    return sorted(set(v or []))


class UserPublic(BaseModel):
    """Safe user representation — never exposes hashed_password or totp_secret."""
    id: int
    username: str
    is_admin: bool
    read_only: bool = False
    grants: list[str] = []
    totp_enabled: bool
    created_at: datetime

    model_config = {"from_attributes": True}

    @field_validator("grants", mode="before")
    @classmethod
    def split_grants(cls, v):
        return _split_grants(v)


class UserCreate(BaseModel):
    username: str
    password: str
    is_admin: bool = False
    read_only: bool = False
    grants: list[str] = []

    @field_validator("username")
    @classmethod
    def check_username(cls, v):
        return _clean_username(v)

    @field_validator("password")
    @classmethod
    def check_password(cls, v):
        return _clean_password(v)


class UserUpdateSelf(BaseModel):
    """Fields a user can change about themselves."""
    username: Optional[str] = None
    password: Optional[str] = None
    current_password: Optional[str] = None   # required to change your own password (if you have one)

    @field_validator("username")
    @classmethod
    def check_username(cls, v):
        return _clean_username(v)

    @field_validator("password")
    @classmethod
    def check_password(cls, v):
        return _clean_password(v)


class UserUpdateAdmin(UserUpdateSelf):
    """Fields an admin can additionally change."""
    is_admin: Optional[bool] = None
    read_only: Optional[bool] = None
    grants: Optional[list[str]] = None
