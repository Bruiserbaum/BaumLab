"""
Retention for tables that would otherwise grow forever.

Syslog, mail relay and nmap history already trim themselves; this covers the rest. Deletes
run in small batches with a commit between each, so a first run against a year of monitor
results never holds the database's write lock long enough to stall other writers.
Runs hourly from the scheduler's thread pool (it's blocking work).
"""
import time
from datetime import datetime, timedelta

from sqlalchemy import text

from ..database import engine
from .config_service import read_config

BATCH = 5000

DEFAULTS = {
    "monitor_results_days": 30,     # one row per monitor per check (≈1,440 a day each at 60 s)
    "alert_log_days": 180,
    "terminal_sessions_days": 365,
    "backup_runs_days": 365,        # the newest run of every job is always kept
    "system_samples_days": 7,
}

# table, timestamp column, extra condition
_RULES = {
    "monitor_results_days": ("monitorresult", "checked_at", ""),
    "alert_log_days": ("alertlog", "at", ""),
    "terminal_sessions_days": ("terminalsession", "started_at", "AND ended_at IS NOT NULL"),
    "backup_runs_days": ("backuprun", "started_at",
                         "AND status != 'running' AND id NOT IN "
                         "(SELECT MAX(id) FROM backuprun GROUP BY kind, target_id, run_type)"),
    "system_samples_days": ("systemsample", "at", ""),
}

_last: dict = {"ran_at": None, "deleted": {}, "error": None}


def settings() -> dict:
    cfg = read_config().get("retention", {})
    out = {}
    for key, default in DEFAULTS.items():
        try:
            out[key] = min(3650, max(1, int(cfg.get(key, default))))
        except (TypeError, ValueError):
            out[key] = default
    return out


def _delete_older(table: str, column: str, extra: str, cutoff: datetime) -> int:
    total = 0
    stamp = cutoff.strftime("%Y-%m-%d %H:%M:%S.%f")
    while True:
        with engine.begin() as conn:
            n = conn.execute(text(
                f"DELETE FROM {table} WHERE rowid IN "
                f"(SELECT rowid FROM {table} WHERE {column} < :cutoff {extra} LIMIT {BATCH})"
            ), {"cutoff": stamp}).rowcount or 0
        total += n
        if n < BATCH:
            return total
        time.sleep(0.05)          # let other writers in between batches


def run() -> dict:
    deleted, error = {}, None
    now = datetime.utcnow()
    for key, days in settings().items():
        table, column, extra = _RULES[key]
        try:
            deleted[table] = _delete_older(table, column, extra, now - timedelta(days=days))
        except Exception as e:          # one table failing mustn't stop the others
            error = f"{table}: {e}"
            print(f"Housekeeping: {error}")
    _last.update(ran_at=now.isoformat(), deleted=deleted, error=error)
    if any(deleted.values()):
        print("Housekeeping: removed " + ", ".join(f"{n:,} {t}" for t, n in deleted.items() if n))
    return dict(_last)


def last() -> dict:
    return dict(_last)
