"""
"Find it for me" for machine backups: look over SSH for a reverse proxy and work out what to back up.

nginx is installed in several ways, each with its files somewhere else: the distribution's package
(/etc/nginx), Nginx Proxy Manager run straight on the machine (/data), or Nginx Proxy Manager in Docker
(wherever its folders are mounted from). One read-only script looks for all of them. It reports paths and
names only, never file contents, so no key or password leaves the machine.
"""
import os
import re

from .ssh_backup import _open

# Lines are "KIND<tab>field<tab>field…". Works in any POSIX shell; tools that are missing are skipped.
SCRIPT = r"""
T=$(printf '\t')
host_ns=$(readlink /proc/1/ns/mnt 2>/dev/null)
seen=
for d in /proc/[0-9]*; do
  a=$(tr '\0' ' ' < "$d/cmdline" 2>/dev/null) || continue
  case "$a" in "nginx: master process"*) ;; *) continue ;; esac
  ns=$(readlink "$d/ns/mnt" 2>/dev/null)
  if [ -n "$ns" ] && [ -n "$host_ns" ] && [ "$ns" != "$host_ns" ]; then echo "CONTAINER_NGINX"; continue; fi
  exe=$(readlink "$d/exe" 2>/dev/null) || exe=
  [ -n "$exe" ] && [ -x "$exe" ] || exe=$(command -v nginx 2>/dev/null)
  conf=$(printf '%s' "$a" | sed -n 's/.* -c *\([^ ]*\).*/\1/p')
  echo "NGINX$T$exe"
  seen=1
  # One directive per line, so configs written on a single line are read too
  [ -n "$exe" ] && "$exe" -T ${conf:+-c "$conf"} 2>/dev/null | tr ';{' '\n\n' | sed -n \
    -e "s/^# configuration file \(.*\):\$/CONF$T\1/p" \
    -e "s/^[[:space:]]*\(ssl_certificate\|ssl_certificate_key\|ssl_trusted_certificate\|ssl_client_certificate\|ssl_dhparam\|auth_basic_user_file\)[[:space:]][[:space:]]*[\"']\{0,1\}\(\/[^\"']*[^\"'[:space:]]\).*/CERT$T\2/p" \
    -e "s/^[[:space:]]*root[[:space:]][[:space:]]*[\"']\{0,1\}\(\/[^\"']*[^\"'[:space:]]\).*/ROOT$T\1/p" |
    while IFS= read -r l; do [ -e "${l#*"$T"}" ] && printf '%s\n' "$l"; done | sort -u
done
for p in /etc/nginx /etc/letsencrypt /etc/letsencrypt.ini /data/database.sqlite /data/nginx/proxy_host /app/config/production.json; do
  [ -e "$p" ] && echo "HAVE$T$p"
done
if command -v docker >/dev/null 2>&1; then
  ids=$(docker ps -aq 2>/dev/null) || echo "NO_DOCKER_ACCESS"
  [ -n "$ids" ] && docker inspect --format 'DOCKER{{"\t"}}{{.Name}}{{"\t"}}{{.Config.Image}}{{"\t"}}{{index .Config.Labels "com.docker.compose.project"}}{{"\t"}}{{index .Config.Labels "com.docker.compose.project.working_dir"}}{{"\t"}}{{range .Mounts}}{{.Source}}>{{.Destination}}|{{end}}' $ids 2>/dev/null |
  while IFS= read -r line; do
    w=$(printf '%s' "$line" | cut -f5)
    [ -n "$w" ] && [ -d "$w" ] && line="$line${T}dir"
    printf '%s\n' "$line"
  done
fi
command -v ss >/dev/null 2>&1 || command -v netstat >/dev/null 2>&1 || echo "NO_PORT_LIST"
(ss -ltnp 2>/dev/null || netstat -ltnp 2>/dev/null) | sed -n 's/.*[:.]\(80\|81\|443\)[[:space:]].*/&/p' | while IFS= read -r l; do echo "LISTEN$T$l"; done
limit=; command -v timeout >/dev/null 2>&1 && limit="timeout 25"
$limit find / -xdev -maxdepth 7 -type d -path '*/nginx/proxy_host' 2>/dev/null | head -5 | sed "s/^/PROXY_HOSTS$T/"
exit 0
"""

_NPM_IMAGE = re.compile(r"nginx-proxy-manager|/npm(plus)?([:@]|$)|npmplus")
_LISTEN = re.compile(r"[:.](80|81|443)\s")


def _under(path: str, folder: str) -> bool:
    return path == folder or path.startswith(folder.rstrip("/") + "/")


def _outside(paths: list[str], folders: list[str]) -> list[str]:
    """The paths no folder in `folders` already covers, without ones covered by another in the list."""
    out: list[str] = []
    for p in sorted({os.path.normpath(p) for p in paths if p.startswith("/")}, key=len):
        if not any(_under(p, f) for f in folders + out):
            out.append(p)
    return out


def _npm_in_docker(containers: list[dict]) -> list[dict]:
    found = []
    for c in containers:
        if not _NPM_IMAGE.search(c["image"]):
            continue
        # Its database container, when it has one, is the other half of the setup
        group = [c] + [o for o in containers if o is not c and c["project"] and o["project"] == c["project"]
                       and any(dst.startswith(("/var/lib/mysql", "/var/lib/postgresql")) for _, dst in o["mounts"])]
        sources = [src for g in group for src, dst in g["mounts"]
                   if src.startswith("/") and dst not in ("/etc/localtime", "/etc/timezone", "/var/run/docker.sock")]
        if c["dir_exists"] and sources and all(_under(s, c["dir"]) for s in sources):
            found.append({"title": "Nginx Proxy Manager in Docker", "profile_key": "nginx-proxy-manager",
                          "vars": {"npm_dir": c["dir"]}, "paths": [],
                          "detail": f"Container {c['name']}, run with Docker Compose from {c['dir']}. "
                                    "The proxy stops for the few seconds the copy takes."})
        elif sources:
            names = " ".join(g["name"] for g in group)
            paths = _outside(sources + ([c["dir"]] if c["dir_exists"] else []), [])
            found.append({"title": "Nginx Proxy Manager in Docker", "profile_key": None, "vars": {}, "paths": paths,
                          "pre_command": f"docker stop {names}", "post_command": f"docker start {' '.join(reversed(names.split()))}",
                          "detail": f"Container {c['name']}, with its files in {', '.join(paths)}. The proxy stops for the few "
                                    "seconds the copy takes. If this Docker is connected in Portainer, a recovery kit is the "
                                    "better backup: it can also recreate the container."})
    return found


def parse(output: str) -> dict:
    """The script's output → {found: [suggestion…], listening: […] (None = can't tell), notes: […]}."""
    rows = [line.split("\t") for line in output.splitlines() if line.strip()]
    of = lambda kind: [r[1] for r in rows if r[0] == kind and len(r) > 1 and r[1]]
    have, confs, certs = set(of("HAVE")), of("CONF"), of("CERT")
    containers = []
    for r in rows:
        if r[0] == "DOCKER" and len(r) >= 6:
            mounts = [tuple(m.split(">", 1)) for m in r[5].split("|") if ">" in m]
            containers.append({"name": r[1].lstrip("/"), "image": r[2], "project": r[3].replace("<no value>", ""),
                               "dir": r[4].replace("<no value>", ""), "mounts": mounts, "dir_exists": r[-1] == "dir"})

    found = _npm_in_docker(containers)
    notes: list[str] = []
    running = any(r[0] == "NGINX" for r in rows)

    if {"/data/nginx/proxy_host", "/data/database.sqlite"} & have:
        base = ["/data", "/etc/letsencrypt"]
        extra = [p for p in ("/etc/letsencrypt.ini", "/app/config/production.json") if p in have]
        # The config that ships with NPM comes back with a new install; only certificates kept elsewhere are added
        extra += _outside(certs, base + ["/etc/nginx", "/usr/local/openresty"])
        found.append({"title": "Nginx Proxy Manager installed on the machine (no Docker)",
                      "profile_key": "nginx-proxy-manager-native", "vars": {}, "paths": extra,
                      "detail": "Its database, proxy hosts and uploaded certificates are in /data, and Let's Encrypt "
                                "certificates in /etc/letsencrypt. Nothing is stopped."})
    elif running or "/etc/nginx" in have:
        covered = ["/etc/nginx", "/etc/letsencrypt"]
        if "/etc/nginx" in have and (not confs or any(_under(c, "/etc/nginx") for c in confs)):
            extra = _outside([os.path.dirname(c) for c in confs if not _under(c, "/etc/nginx")]
                             + [c for c in certs if not any(_under(c, f) for f in covered)], covered)
            key = "nginx" if "/etc/letsencrypt" in have else None
            found.append({"title": "nginx", "profile_key": key, "vars": {},
                          "paths": extra if key else ["/etc/nginx", *extra],
                          "detail": "Sites are in /etc/nginx" + (" and certificates in /etc/letsencrypt" if key else "")
                                    + (f", plus {', '.join(extra)}" if extra else "") + ". Nothing is stopped."})
        elif confs:
            paths = _outside([os.path.dirname(c) for c in confs] + certs
                             + (["/etc/letsencrypt"] if "/etc/letsencrypt" in have else []), [])
            found.append({"title": "nginx in its own folder", "profile_key": None, "vars": {}, "paths": paths,
                          "detail": f"The running nginx reads its config from {confs[0]}. Nothing is stopped."})
        roots = _outside([r for r in of("ROOT") if not _under(r, "/usr/share")], covered)
        if found and roots:
            notes.append(f"nginx also serves files from {', '.join(roots[:5])}. Add that under Extra paths if you want those files too.")

    if not found:
        for p in of("PROXY_HOSTS"):
            root = os.path.dirname(os.path.dirname(p))
            notes.append(f"There are Nginx Proxy Manager files in {root}, but nothing here is running from them. "
                         "They may belong to a container or virtual machine with its own address: add that one as an SSH host instead.")
        if any(r[0] == "CONTAINER_NGINX" for r in rows):
            notes.append("nginx runs here inside a container BaumLab couldn't identify.")
    if any(r[0] == "NO_DOCKER_ACCESS" for r in rows):
        notes.append("Docker is installed but this login can't list its containers. Turn on Use sudo and look again.")
    listening = []
    for text in of("LISTEN"):
        port = _LISTEN.search(text)
        name = re.search(r'\(\("([^"]+)"', text) or re.search(r"\d+/(\S+)\s*$", text)
        item = f"{name.group(1) if name else 'unknown program'} on port {port.group(1)}" if port else None
        if item and item not in listening:
            listening.append(item)
    known = not any(r[0] == "NO_PORT_LIST" for r in rows)
    return {"found": found, "listening": sorted(listening) if known else None, "notes": notes}


async def detect(host_id: int, use_sudo: bool, actor: str) -> dict:
    m = await _open(host_id, actor, use_sudo)
    try:
        r = await m.run(SCRIPT, timeout=90)
        return {**parse(r.stdout or ""), "host": f"{m.host.username}@{m.host.address}"}
    finally:
        m.conn.close()
