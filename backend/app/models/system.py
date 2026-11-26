from datetime import datetime
from typing import Optional
from sqlmodel import Field, SQLModel


class SystemSample(SQLModel, table=True):
    """One utilization reading (every minute), kept a week, for the System page's history and peaks."""
    id: Optional[int] = Field(default=None, primary_key=True)
    at: datetime = Field(default_factory=datetime.utcnow, index=True)
    # Whole machine (as /proc in the API container sees it — the Docker host's kernel)
    cpu_pct: Optional[float] = None
    load1: Optional[float] = None
    mem_used: Optional[int] = None            # bytes, total − available
    mem_total: Optional[int] = None
    swap_used: Optional[int] = None
    # BaumLab's own containers combined (Docker stats)
    stack_cpu_pct: Optional[float] = None     # % of the whole machine
    stack_mem: Optional[int] = None
    stack_net_rx: Optional[float] = None      # bytes/s
    stack_net_tx: Optional[float] = None
    stack_disk_read: Optional[float] = None   # bytes/s
    stack_disk_write: Optional[float] = None
    # Filesystem holding BaumLab's data folder
    disk_used: Optional[int] = None
    disk_total: Optional[int] = None
    db_size: Optional[int] = None
