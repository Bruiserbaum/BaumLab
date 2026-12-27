"""
Service profiles for machine (SSH) backups: reusable recipes such as "nginx proxy" or "WordPress".

A profile lists paths, tar excludes, database dump commands, and commands to run before / after
the backup and after a restore. Any of them may use {{variables}} that each backup fills in:
  - in PATHS and EXCLUDES the value is inserted as-is;
  - in COMMANDS it is inserted already shell-quoted, so `cd {{app_dir}}` is safe with spaces.
Secret variables are stored encrypted on the backup and never written to run logs: logs show
commands with secrets as <name>.

A backup can stack several profiles (one box running nginx and WordPress) plus its own extra
paths and commands. Before-commands run in profile order and after-commands in reverse, so
stopping A then B is undone by starting B then A. Dumps run first, while services are still up.
"""
import json
import os
import re
import shlex
from datetime import datetime
from typing import Optional

from sqlmodel import Session, select

from ..database import engine
from ..models.backup import SshBackup, SshBackupProfile
from .config_service import decrypt, encrypt

VAR_RE = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}")
VAR_NAME = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
DUMP_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,80}$")
MASK = "••••••••"


class ProfileError(Exception):
    pass


# ── Built-in profiles ──────────────────────────────────────────────────────────
# Refreshed from here on every start, so fixes reach existing installs. Read-only in the UI:
# duplicate one to change it.

_COMPOSE = "if docker compose version >/dev/null 2>&1; then docker compose {verb}; else docker-compose {verb}; fi"

_WP_DUMP = r"""f={{site_root}}/wp-config.php
[ -r "$f" ] || { echo "Can't read $f" >&2; exit 1; }
g() { sed -n "s/^[[:space:]]*define([[:space:]]*['\"]$1['\"][[:space:]]*,[[:space:]]*['\"]\([^'\"]*\)['\"].*/\1/p" "$f" | head -n1; }
h=$(g DB_HOST); host=${h%%:*}; port=3306
case "$h" in *:[0-9]*) port=${h##*:};; esac
MYSQL_PWD=$(g DB_PASSWORD) mysqldump --single-transaction --quick --no-tablespaces -h "${host:-localhost}" -P "$port" -u "$(g DB_USER)" "$(g DB_NAME)"
"""

# A consistent copy of NPM's live database: a plain file copy could catch it halfway through a write.
_NPM_DB = r"""[ -f /data/database.sqlite ] || { echo "no /data/database.sqlite (is NPM using MySQL?)" >&2; exit 1; }
t=$(mktemp) && python3 -c 'import sqlite3, sys
src, dst = sqlite3.connect("file:/data/database.sqlite?mode=ro", uri=True), sqlite3.connect(sys.argv[1])
src.backup(dst)
ok = dst.execute("PRAGMA integrity_check").fetchone()[0]
sys.exit(0 if ok == "ok" else "the database is damaged: " + ok)' "$t" && cat "$t"
r=$?; rm -f "$t"; exit $r
"""

BUILTINS = [
    {"key": "nginx", "name": "nginx (reverse proxy / web server)",
     "description": "Site configs and TLS certificates. Safe to copy while nginx runs.",
     "paths": ["/etc/nginx", "/etc/letsencrypt"],
     "after_restore": "nginx -t && systemctl reload nginx"},
    {"key": "nginx-proxy-manager", "name": "Nginx Proxy Manager (Docker Compose)",
     "description": "The NPM folder: its database, proxy hosts and certificates. Stopped briefly so the database copy is consistent.",
     "variables": [{"name": "npm_dir", "label": "NPM folder", "default": "/opt/npm",
                    "hint": "the folder with docker-compose.yml, data/ and letsencrypt/"}],
     "paths": ["{{npm_dir}}"],
     "pre_command": "cd {{npm_dir}} && " + _COMPOSE.format(verb="stop"),
     "post_command": "cd {{npm_dir}} && " + _COMPOSE.format(verb="start"),
     "after_restore": "cd {{npm_dir}} && " + _COMPOSE.format(verb="up -d")},
    {"key": "nginx-proxy-manager-native", "name": "Nginx Proxy Manager (installed without Docker)",
     "description": "NPM running straight on the machine or in an LXC container: its database, proxy hosts, access lists and "
                    "certificates. Nothing is stopped. To rebuild, install NPM the same way on the new machine, then restore.",
     "paths": ["/data", "/etc/letsencrypt"],
     "excludes": ["data/logs/*"],
     "dumps": [{"name": "npm-database.sqlite", "command": _NPM_DB,
                "restore_hint": "only needed if /data/database.sqlite is damaged: systemctl stop npm, copy it there, systemctl start npm"}],
     "after_restore": "systemctl restart npm && systemctl restart openresty"},
    {"key": "wordpress", "name": "WordPress",
     "description": "The site folder (themes, plugins, uploads, wp-config.php) and a database dump. "
                    "Database login is read from wp-config.php — needs mysqldump on the machine.",
     "variables": [{"name": "site_root", "label": "Site folder", "default": "/var/www/html",
                    "hint": "the folder containing wp-config.php"}],
     "paths": ["{{site_root}}"],
     "excludes": ["wp-content/cache", "wp-content/upgrade", "wp-content/updraft"],
     "dumps": [{"name": "wordpress.sql", "command": _WP_DUMP,
                "restore_hint": "mysql -u <DB_USER> -p <DB_NAME> < wordpress.sql"}]},
    {"key": "apache", "name": "Apache",
     "description": "Apache configs, TLS certificates and the web root.",
     "paths": ["/etc/apache2", "/etc/httpd", "/etc/letsencrypt", "/var/www"],
     "after_restore": "apachectl configtest && (systemctl reload apache2 || systemctl reload httpd)"},
    {"key": "caddy", "name": "Caddy",
     "description": "Caddyfile and Caddy's certificates / state.",
     "paths": ["/etc/caddy", "/var/lib/caddy"],
     "after_restore": "systemctl reload caddy"},
    {"key": "traefik", "name": "Traefik (files)",
     "description": "Static and dynamic config, including acme.json certificates.",
     "paths": ["/etc/traefik"]},
    {"key": "letsencrypt", "name": "Let's Encrypt certificates",
     "description": "certbot's certificates, keys and renewal settings.",
     "paths": ["/etc/letsencrypt"]},
    {"key": "compose-app", "name": "Docker Compose app (folder)",
     "description": "Any app run with docker compose from one folder (compose file, .env, bind-mounted data). Stopped while copied.",
     "variables": [{"name": "app_dir", "label": "App folder", "default": "/opt/app",
                    "hint": "the folder with docker-compose.yml"}],
     "paths": ["{{app_dir}}"],
     "pre_command": "cd {{app_dir}} && " + _COMPOSE.format(verb="stop"),
     "post_command": "cd {{app_dir}} && " + _COMPOSE.format(verb="start"),
     "after_restore": "cd {{app_dir}} && " + _COMPOSE.format(verb="up -d")},
    {"key": "mysql", "name": "MySQL / MariaDB server",
     "description": "A dump of every database (as root, over the local socket) plus the server config.",
     "paths": ["/etc/mysql"],
     "dumps": [{"name": "all-databases.sql",
                "command": "mysqldump --all-databases --single-transaction --quick --routines --events --triggers",
                "restore_hint": "mysql < all-databases.sql"}]},
    {"key": "postgres", "name": "PostgreSQL server",
     "description": "pg_dumpall of the whole cluster (roles included) plus the server config.",
     "paths": ["/etc/postgresql"],
     "dumps": [{"name": "all-databases.sql", "command": "cd / && su -s /bin/sh postgres -c pg_dumpall",
                "restore_hint": "su postgres -c 'psql -f all-databases.sql'"}]},
    {"key": "pihole", "name": "Pi-hole",
     "description": "Settings, lists and local DNS records.",
     "paths": ["/etc/pihole", "/etc/dnsmasq.d"],
     "after_restore": "pihole restartdns"},
    {"key": "wireguard", "name": "WireGuard",
     "description": "Interface configs and keys.",
     "paths": ["/etc/wireguard"]},
    {"key": "etc", "name": "System config (all of /etc)",
     "description": "Everything under /etc — a broad safety net for a hand-built box.",
     "paths": ["/etc"]},
]

_FIELDS = ("name", "description", "variables", "paths", "excludes", "dumps", "pre_command", "post_command", "after_restore")


def _defaults(spec: dict) -> dict:
    return {"description": "", "variables": [], "paths": [], "excludes": [], "dumps": [],
            "pre_command": None, "post_command": None, "after_restore": None, **spec}


def seed():
    """Create / refresh the built-in profiles."""
    with Session(engine) as s:
        existing = {p.key: p for p in s.exec(select(SshBackupProfile).where(SshBackupProfile.builtin == True)).all()}  # noqa: E712
        for raw in BUILTINS:
            try:
                spec = validate(raw)          # same normalisation as user profiles (adds secret: False…)
            except ProfileError as e:
                print(f"Built-in backup profile {raw.get('key')} skipped: {e}")
                continue
            p = existing.get(raw["key"]) or SshBackupProfile(key=raw["key"], builtin=True, name=spec["name"])
            store(p, spec)
            s.add(p)
        s.commit()


# ── Validation / storage ───────────────────────────────────────────────────────

def _norm_path(p: str) -> str:
    p = (p or "").strip()
    if not p.startswith("/") and not p.startswith("{{"):
        raise ProfileError(f"'{p}' isn't an absolute path (start it with / or a {{{{variable}}}})")
    return p


def validate(spec: dict) -> dict:
    """Normalise a profile definition; raises ProfileError with a readable message."""
    spec = _defaults(spec)
    if not (spec["name"] or "").strip():
        raise ProfileError("Give the profile a name")
    names = set()
    variables = []
    for v in spec["variables"] or []:
        n = (v.get("name") or "").strip()
        if not VAR_NAME.match(n):
            raise ProfileError(f"Variable name '{n}' should be lower_case letters, digits and _ (starting with a letter)")
        if n in names:
            raise ProfileError(f"Variable '{n}' is listed twice")
        names.add(n)
        variables.append({"name": n, "label": (v.get("label") or n).strip()[:60], "default": v.get("default") or "",
                          "secret": bool(v.get("secret")), "hint": (v.get("hint") or "").strip()[:200]})
    if any(v["secret"] and v["default"] for v in variables):
        raise ProfileError("Secret variables can't have a default — each backup enters its own")
    paths = [_norm_path(p) for p in spec["paths"] or [] if (p or "").strip()]
    excludes = [x.strip() for x in spec["excludes"] or [] if (x or "").strip()]
    dumps = []
    for d in spec["dumps"] or []:
        name, cmd = (d.get("name") or "").strip(), (d.get("command") or "").strip()
        if not name and not cmd:
            continue
        if not DUMP_NAME.match(name):
            raise ProfileError(f"Dump file name '{name}' may only use letters, digits, . _ -")
        if not cmd:
            raise ProfileError(f"Dump {name} has no command")
        dumps.append({"name": name, "command": cmd, "restore_hint": (d.get("restore_hint") or "").strip()})
    if len({d["name"] for d in dumps}) != len(dumps):
        raise ProfileError("Two dumps share a file name")
    if not paths and not dumps:
        raise ProfileError("A profile needs at least one path or one dump")
    commands = {k: (spec[k] or "").strip() or None for k in ("pre_command", "post_command", "after_restore")}
    texts = paths + excludes + [d["command"] for d in dumps] + [d["restore_hint"] for d in dumps] + [c for c in commands.values() if c]
    unknown = sorted({m for t in texts for m in VAR_RE.findall(t)} - names)
    if unknown:
        raise ProfileError(f"Uses undefined variable{'s' if len(unknown) > 1 else ''}: {', '.join(unknown)} — add {'them' if len(unknown) > 1 else 'it'} under Variables")
    return {"name": spec["name"].strip()[:80], "description": (spec["description"] or "").strip()[:500],
            "variables": variables, "paths": paths, "excludes": excludes, "dumps": dumps, **commands}


def store(p: SshBackupProfile, spec: dict):
    p.name, p.description = spec["name"], spec["description"]
    for k in ("variables", "paths", "excludes", "dumps"):
        setattr(p, k, json.dumps(spec[k]))
    p.pre_command, p.post_command, p.after_restore = spec["pre_command"], spec["post_command"], spec["after_restore"]
    p.updated_at = datetime.utcnow()


def to_dict(p: SshBackupProfile, used_by: Optional[list[str]] = None) -> dict:
    return {"id": p.id, "key": p.key, "builtin": p.builtin, "name": p.name, "description": p.description,
            "variables": json.loads(p.variables or "[]"), "paths": json.loads(p.paths or "[]"),
            "excludes": json.loads(p.excludes or "[]"), "dumps": json.loads(p.dumps or "[]"),
            "pre_command": p.pre_command, "post_command": p.post_command, "after_restore": p.after_restore,
            "used_by": used_by or [], "updated_at": p.updated_at}


def export(p: SshBackupProfile) -> dict:
    d = to_dict(p)
    return {"baumlab_ssh_profile": 1, **{k: d[k] for k in _FIELDS}}


def used_by(session: Session, profile_id: int) -> list[str]:
    out = []
    for b in session.exec(select(SshBackup)).all():
        if any(e.get("profile_id") == profile_id for e in json.loads(b.profiles or "[]")):
            out.append(b.name)
    return out


# ── A backup's profile entries ─────────────────────────────────────────────────

def clean_entries(session: Session, entries: list[dict], old_raw: str) -> list[dict]:
    """Validate the profiles chosen on a backup; encrypt secret values (MASK keeps the stored one)."""
    old = {e.get("profile_id"): e.get("vars", {}) for e in json.loads(old_raw or "[]")}
    out, seen = [], set()
    for e in entries:
        pid = e.get("profile_id")
        p = session.get(SshBackupProfile, pid) if isinstance(pid, int) else None
        if not p:
            raise ProfileError("One of the chosen profiles no longer exists")
        if pid in seen:
            raise ProfileError(f"{p.name} is added twice")
        seen.add(pid)
        given = e.get("vars") or {}
        values = {}
        for v in json.loads(p.variables or "[]"):
            val = given.get(v["name"])
            if v["secret"]:
                if val == MASK:
                    val = old.get(pid, {}).get(v["name"]) or ""
                elif val:
                    val = encrypt(str(val))
                if not val:
                    raise ProfileError(f"{p.name}: enter a value for {v['label']}")
            else:
                val = str(val if val is not None else v["default"]).strip()
                if not val:
                    raise ProfileError(f"{p.name}: enter a value for {v['label']}")
            values[v["name"]] = val
        out.append({"profile_id": pid, "vars": values})
    return out


def masked_entries(session: Session, raw: str) -> list[dict]:
    """A backup's profile entries for the browser: secret values replaced by MASK."""
    out = []
    for e in json.loads(raw or "[]"):
        p = session.get(SshBackupProfile, e.get("profile_id"))
        secrets = {v["name"] for v in json.loads(p.variables or "[]") if v.get("secret")} if p else set()
        out.append({"profile_id": e.get("profile_id"), "name": p.name if p else "(deleted profile)",
                    "vars": {k: (MASK if k in secrets and v else v) for k, v in (e.get("vars") or {}).items()}})
    return out


# ── Rendering / the run plan ───────────────────────────────────────────────────

def render(template: str, values: dict, quote: bool) -> str:
    def sub(m):
        name = m.group(1)
        if name not in values:
            raise ProfileError(f"No value for {{{{{name}}}}}")
        return shlex.quote(values[name]) if quote else values[name]
    return VAR_RE.sub(sub, template)


def plan(job: SshBackup) -> dict:
    """Everything a run does, with variables filled in.

    Commands come as {label, cmd, display}: `display` hides secret values and is what goes in logs."""
    result = {"paths": [], "excludes": [], "dumps": [], "pre": [], "post": [], "after_restore": [], "profiles": []}
    with Session(engine) as s:
        entries = json.loads(job.profiles or "[]")
        profiles = {e["profile_id"]: s.get(SshBackupProfile, e["profile_id"]) for e in entries}
    post_by_profile = []
    for e in entries:
        p = profiles.get(e["profile_id"])
        if not p:
            raise ProfileError("A profile this backup uses was deleted — edit the backup")
        spec = to_dict(p)
        secrets = {v["name"] for v in spec["variables"] if v["secret"]}
        values, shown = {}, {}
        for v in spec["variables"]:
            raw = (e.get("vars") or {}).get(v["name"], v["default"])
            if not raw:          # e.g. the profile gained a variable after this backup was set up
                raise ProfileError(f"{p.name}: no value for {v['label']} — edit the backup and fill it in")
            values[v["name"]] = decrypt(raw) if v["name"] in secrets else raw
            shown[v["name"]] = f"<{v['name']}>" if v["name"] in secrets else values[v["name"]]

        def cmd(t):
            return {"label": p.name, "cmd": render(t, values, True), "display": render(t, shown, True)}

        result["profiles"].append({"name": p.name, "vars": shown})
        result["paths"] += [os.path.normpath(render(t, values, False)) for t in spec["paths"]]
        result["excludes"] += [render(t, values, False) for t in spec["excludes"]]
        for d in spec["dumps"]:
            result["dumps"].append({**cmd(d["command"]), "name": d["name"],
                                    "restore_hint": render(d["restore_hint"], shown, False) if d["restore_hint"] else ""})
        if spec["pre_command"]:
            result["pre"].append(cmd(spec["pre_command"]))
        post_by_profile.append(cmd(spec["post_command"]) if spec["post_command"] else None)
        if spec["after_restore"]:
            result["after_restore"].append(cmd(spec["after_restore"]))

    # The backup's own extras: paths after the profiles', its before-command last, its after-command first
    result["paths"] += json.loads(job.paths or "[]")
    result["excludes"] += json.loads(job.excludes or "[]")
    if job.pre_command:
        result["pre"].append({"label": "this backup", "cmd": job.pre_command, "display": job.pre_command})
    if job.post_command:
        result["post"].append({"label": "this backup", "cmd": job.post_command, "display": job.post_command})
    result["post"] += [c for c in reversed(post_by_profile) if c]

    seen, paths = set(), []
    for p in result["paths"]:
        if p == "/" or not p.startswith("/"):
            raise ProfileError(f"'{p}' isn't a folder BaumLab will back up (absolute path, not / itself)")
        if p not in seen:
            seen.add(p)
            paths.append(p)
    result["paths"] = paths
    result["excludes"] = list(dict.fromkeys(result["excludes"]))
    # Two profiles writing the same dump name: keep both, numbered
    names = {}
    for d in result["dumps"]:
        n = names.get(d["name"], 0)
        names[d["name"]] = n + 1
        if n:
            stem, dot, ext = d["name"].rpartition(".")
            d["name"] = f"{stem}-{n + 1}.{ext}" if dot else f"{d['name']}-{n + 1}"
    return result
