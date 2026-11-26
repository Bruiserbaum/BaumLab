from datetime import datetime
from typing import Optional
from sqlmodel import Field, SQLModel


class NmapScan(SQLModel, table=True):
    """One run on the Nmap page: what was asked, the live/final output, and the parsed result."""
    id: Optional[int] = Field(default=None, primary_key=True)
    profile: str                                # key in nmap_runner.PROFILES
    targets: str                                # space-separated, as validated
    args: str = "[]"                            # JSON list: the exact nmap arguments used
    status: str = "running"                     # running | done | failed | cancelled
    requested_by: str = ""
    started_at: datetime = Field(default_factory=datetime.utcnow, index=True)
    finished_at: Optional[datetime] = None
    hosts_up: Optional[int] = None
    hosts_total: Optional[int] = None
    open_ports: Optional[int] = None
    summary: Optional[str] = None               # nmap's own "Nmap done: …" line
    error: Optional[str] = None
    log: str = ""                               # human-readable output (capped)
    result: Optional[str] = None                # JSON: parsed hosts
    xml: Optional[str] = None                   # raw -oX output (capped), for download
