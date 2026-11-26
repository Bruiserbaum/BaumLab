import re
from datetime import datetime
from typing import Optional
from pydantic import field_validator
from sqlmodel import Field, SQLModel


class MonitorTarget(SQLModel, table=True):
    """A service/host the user wants to keep an eye on."""
    id: Optional[int] = Field(default=None, primary_key=True)
    name: str                              # "Plex", "Home Assistant", etc.
    host: str                              # IP or hostname
    port: Optional[int] = None            # None = ICMP ping only
    protocol: str = "icmp"               # icmp | tcp | http | https
    interval_seconds: int = 60            # How often to check
    enabled: bool = True
    # Status page: whether it is listed, and the port it is reached on from outside
    # (router port-forward / reverse proxy). Documentation only, never checked.
    public: bool = True
    external_port: Optional[int] = None
    created_at: datetime = Field(default_factory=datetime.utcnow)


class MonitorResult(SQLModel, table=True):
    """One data point from a monitor check."""
    id: Optional[int] = Field(default=None, primary_key=True)
    target_id: int = Field(foreign_key="monitortarget.id", index=True)
    checked_at: datetime = Field(default_factory=datetime.utcnow)
    is_up: bool
    latency_ms: Optional[float] = None
    status_code: Optional[int] = None    # HTTP checks only
    error: Optional[str] = None


PROTOCOLS = ("icmp", "tcp", "http", "https")
# IPv4/IPv6 literal or DNS name — nothing that a command line or URL could read as more
_HOST_RE = re.compile(r"^[A-Za-z0-9_.:\[\]%-]{1,253}$")


class MonitorTargetCreate(SQLModel):
    name: str = Field(min_length=1, max_length=120)
    host: str
    port: Optional[int] = Field(default=None, ge=1, le=65535)
    protocol: str = "icmp"
    interval_seconds: int = Field(default=60, ge=10, le=86400)
    enabled: bool = True
    public: bool = True
    external_port: Optional[int] = Field(default=None, ge=1, le=65535)

    @field_validator("host")
    @classmethod
    def _host(cls, v: str) -> str:
        v = (v or "").strip()
        if not _HOST_RE.match(v) or v.startswith("-"):
            raise ValueError("Enter an IP address or hostname (no scheme, path or spaces)")
        return v

    @field_validator("protocol")
    @classmethod
    def _protocol(cls, v: str) -> str:
        v = (v or "").strip().lower()
        if v not in PROTOCOLS:
            raise ValueError(f"Protocol must be one of {', '.join(PROTOCOLS)}")
        return v
