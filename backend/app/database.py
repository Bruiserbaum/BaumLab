from sqlmodel import SQLModel, create_engine, Session
import os

# Ensure all models are registered with SQLModel.metadata before create_all()
from .models import syslog as _syslog_models   # noqa: F401
from .models import portainer as _portainer_models  # noqa: F401
from .models import vuln_schedule as _vuln_schedule_models  # noqa: F401
from .models import service as _service_models  # noqa: F401
from .models import vault as _vault_models  # noqa: F401
from .models import repo as _repo_models  # noqa: F401
from .models import backup as _backup_models  # noqa: F401
from .models import alert as _alert_models  # noqa: F401
from .models import cert as _cert_models  # noqa: F401
from .models import bookmark as _bookmark_models  # noqa: F401
from .models import terminal as _terminal_models  # noqa: F401
from .models import mail_relay as _mail_relay_models  # noqa: F401
from .models import rack as _rack_models  # noqa: F401
from .models import nmap as _nmap_models  # noqa: F401
from .models import system as _system_models  # noqa: F401

DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./data/baumlab.db")

# connect_args only needed for SQLite
connect_args = {"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {}
engine = create_engine(DATABASE_URL, connect_args=connect_args)

if DATABASE_URL.startswith("sqlite"):
    from sqlalchemy import event

    @event.listens_for(engine, "connect")
    def _sqlite_pragmas(dbapi_conn, _record):
        # Many background writers share this file (syslog, container logs, mail relay,
        # Portainer polls, retention trims). In the default rollback-journal mode a writer
        # also blocks readers, and the driver gives up after 5s with "database is locked".
        # WAL lets reads run alongside a write; busy_timeout makes writers queue instead of failing.
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA synchronous=NORMAL")
        cur.execute("PRAGMA busy_timeout=30000")
        cur.close()


def create_db_and_tables():
    SQLModel.metadata.create_all(engine)


def migrate_db():
    """Add new columns to existing tables (SQLite ALTER TABLE, idempotent)."""
    from sqlalchemy import text
    migrations = [
        "ALTER TABLE user ADD COLUMN totp_secret TEXT",
        "ALTER TABLE user ADD COLUMN totp_enabled BOOLEAN NOT NULL DEFAULT 0",
        "ALTER TABLE user ADD COLUMN oidc_sub TEXT",
        "CREATE INDEX IF NOT EXISTS ix_user_oidc_sub ON user (oidc_sub)",
        "ALTER TABLE service ADD COLUMN status TEXT NOT NULL DEFAULT 'active'",
        "ALTER TABLE service ADD COLUMN decommissioned_at DATETIME",
        "ALTER TABLE service ADD COLUMN credential_ref TEXT",
        "ALTER TABLE containersnapshot ADD COLUMN host TEXT NOT NULL DEFAULT ''",
        "ALTER TABLE containersnapshot ADD COLUMN ports TEXT NOT NULL DEFAULT ''",
        "ALTER TABLE service ADD COLUMN icon TEXT",
        "ALTER TABLE service ADD COLUMN launchpad BOOLEAN NOT NULL DEFAULT 1",
        "ALTER TABLE service ADD COLUMN launchpad_group TEXT",
        "ALTER TABLE service ADD COLUMN launchpad_order INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE service ADD COLUMN launchpad_public BOOLEAN NOT NULL DEFAULT 0",
        "ALTER TABLE syslogmessage ADD COLUMN source TEXT NOT NULL DEFAULT 'network'",
        "CREATE INDEX IF NOT EXISTS ix_syslogmessage_source ON syslogmessage (source)",
        "ALTER TABLE service ADD COLUMN container_connection TEXT",
        "ALTER TABLE service ADD COLUMN container_endpoint_id INTEGER",
        "ALTER TABLE service ADD COLUMN container_name TEXT",
        'ALTER TABLE bookmark ADD COLUMN "order" INTEGER NOT NULL DEFAULT 0',
        "ALTER TABLE bookmark ADD COLUMN public BOOLEAN NOT NULL DEFAULT 0",
        "ALTER TABLE recoverykit ADD COLUMN cold_copy_fallback BOOLEAN NOT NULL DEFAULT 1",
        "ALTER TABLE recoverykit ADD COLUMN last_verified_at DATETIME",
        "ALTER TABLE recoverykit ADD COLUMN last_verify_status TEXT",
        "ALTER TABLE recoverykit ADD COLUMN last_verify_message TEXT",
        "ALTER TABLE sshbackup ADD COLUMN profiles TEXT NOT NULL DEFAULT '[]'",
        "ALTER TABLE monitortarget ADD COLUMN public BOOLEAN NOT NULL DEFAULT 1",
        "ALTER TABLE monitortarget ADD COLUMN external_port INTEGER",
        # Bumped on password / 2FA changes so older login tokens stop working
        "ALTER TABLE user ADD COLUMN token_version INTEGER NOT NULL DEFAULT 0",
        # Read-only accounts and per-area grants. Existing users keep today's access: operators, no grants.
        "ALTER TABLE user ADD COLUMN read_only BOOLEAN NOT NULL DEFAULT 0",
        "ALTER TABLE user ADD COLUMN grants TEXT NOT NULL DEFAULT ''",
        # "Latest result per monitor" (monitor loop, status page) without sorting every row of a target
        "CREATE INDEX IF NOT EXISTS ix_monitorresult_target_checked ON monitorresult (target_id, checked_at)",
    ]
    with engine.connect() as conn:
        for stmt in migrations:
            try:
                conn.execute(text(stmt))
                conn.commit()
            except Exception:
                pass  # Column already exists


def get_session():
    with Session(engine) as session:
        yield session
