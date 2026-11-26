"""
The Nmap page: run nmap with a chosen profile, stream its output, parse the XML.

nmap is always started with an argument list (never a shell), targets are validated, and
"advanced options" go through an allow/deny check, so a scan can't write files, read target
lists from disk or pick random internet hosts. Runs are asyncio subprocesses: they don't tie up
a worker thread, and Stop really stops nmap.
"""
import asyncio
import ipaddress
import json
import os
import re
import shlex
import tempfile
import xml.etree.ElementTree as ET
from datetime import datetime
from typing import Optional

from sqlmodel import Session, select

from ..database import engine
from ..models.nmap import NmapScan

MAX_RUNNING = 3
LOG_CAP = 400_000            # characters of human output kept
XML_CAP = 8_000_000          # characters of XML kept for download
MAX_TARGETS = 64

# key → definition. `args` never include targets or output options; those are added by the runner.
PROFILES = {
    "discover": {"label": "Host discovery", "group": "Discovery",
                 "description": "Which addresses answer (ping sweep), with hostnames — and MAC / vendor on the local segment. No port scan.",
                 "args": ["-sn"], "ports": False},
    "quick": {"label": "Quick ports", "group": "Ports",
              "description": "The 100 most common TCP ports.", "args": ["-F", "-sV", "--version-light"]},
    "top1000": {"label": "Top 1000 ports + versions", "group": "Ports",
                "description": "nmap's default 1000 TCP ports, identifying what runs on each.", "args": ["-sV"]},
    "alltcp": {"label": "All 65535 TCP ports", "group": "Ports", "slow": True,
               "description": "Every TCP port, then versions of the open ones. Thorough; minutes per host.",
               "args": ["-p-", "-sV", "--version-light"]},
    "udp": {"label": "Top UDP ports", "group": "Ports", "slow": True,
            "description": "The 50 most common UDP services (DNS, DHCP, SNMP, NTP, mDNS…). UDP is slow by nature.",
            "args": ["-sU", "--top-ports", "50", "-sV", "--version-light"]},
    "services": {"label": "Services + default scripts", "group": "Deep",
                 "description": "Versions plus nmap's safe default scripts: titles, certificates, banners, SSH keys, SMB info.",
                 "args": ["-sV", "-sC"]},
    "os": {"label": "OS detection", "group": "Deep",
           "description": "Fingerprints the operating system (needs at least one open and one closed port).",
           "args": ["-O", "--osscan-guess", "-F"]},
    "tls": {"label": "TLS / certificate audit", "group": "Deep",
            "description": "Certificates and accepted ciphers / protocol versions on TLS ports, graded by nmap.",
            "args": ["-sV", "--script", "ssl-cert,ssl-enum-ciphers"], "default_ports": "443,465,636,853,993,995,8443,9443"},
    "web": {"label": "Web servers", "group": "Deep",
            "description": "Page titles, server headers, allowed methods and robots.txt on web ports.",
            "args": ["-sV", "--script", "http-title,http-server-header,http-methods,http-robots.txt,http-headers"],
            "default_ports": "80,443,3000,5000,8000,8080,8081,8443,8888,9000,9443"},
    "smb": {"label": "Windows / SMB", "group": "Deep",
            "description": "OS, domain, shares and signing settings of SMB hosts (NAS boxes, Windows PCs).",
            "args": ["--script", "smb-os-discovery,smb-security-mode,smb2-security-mode,smb-enum-shares,smb-protocols"],
            "default_ports": "139,445"},
    "traceroute": {"label": "Traceroute", "group": "Discovery",
                   "description": "The network path (hops) to each target.", "args": ["-sn", "--traceroute"], "ports": False},
    "vuln": {"label": "Known vulnerabilities", "group": "Security", "slow": True, "intrusive": True,
             "description": "nmap's vuln scripts: checks for known CVEs on the services found. Can be noisy — use on your own hosts only.",
             "args": ["-sV", "--script", "vuln"]},
    "firewall": {"label": "Firewall check (ACK scan)", "group": "Security",
                 "description": "Which ports a firewall filters versus lets through (unfiltered), without opening connections.",
                 "args": ["-sA"]},
    "custom": {"label": "Custom", "group": "Custom",
               "description": "Only your advanced options (plus ports / timing below).", "args": []},
}

TIMINGS = {"polite": "-T2", "normal": "-T3", "aggressive": "-T4", "insane": "-T5"}

# Advanced options that are refused: file output / input, random internet targets, resuming,
# and anything that changes where nmap reads its data files from.
_DENY_EXACT = {"-iL", "-iR", "--resume", "--stylesheet", "--datadir", "--servicedb", "--versiondb",
               "--script-args-file", "--excludefile", "--webxml", "--no-stylesheet", "--append-output",
               "--privileged", "--unprivileged", "--interactive"}
_DENY_PREFIX = ("-o", "--log-errors")
_HOST_RE = re.compile(r"^(?=.{1,253}$)[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*\.?$")
_RANGE_RE = re.compile(r"^(\d{1,3}|\d{1,3}-\d{1,3})(\.(\d{1,3}|\d{1,3}-\d{1,3}|\*)){3}$")   # 192.168.1.1-50, 10.0.*.1
_PORTS_RE = re.compile(r"^[TUS:0-9,\-]{1,400}$")

_procs: dict[int, asyncio.subprocess.Process] = {}
_logs: dict[int, list[str]] = {}
_tasks: set = set()


class NmapError(Exception):
    pass


def profiles() -> list[dict]:
    return [{"key": k, **{f: v for f, v in p.items() if f != "args"}, "args": " ".join(p["args"])}
            for k, p in PROFILES.items()]


def parse_targets(raw: str) -> list[str]:
    items = [t for t in re.split(r"[\s,]+", raw or "") if t]
    if not items:
        raise NmapError("Enter at least one target (IP, hostname, CIDR like 192.168.1.0/24, or range like 192.168.1.10-50)")
    if len(items) > MAX_TARGETS:
        raise NmapError(f"At most {MAX_TARGETS} targets per scan")
    for t in items:
        if t.startswith("-"):
            raise NmapError(f"'{t}' isn't a target")
        try:
            net = ipaddress.ip_network(t, strict=False)
            if net.version == 4 and net.prefixlen < 16:
                raise NmapError(f"{t} is {net.num_addresses:,} addresses — scan /16 or smaller")
            continue
        except ValueError:
            pass
        if _RANGE_RE.match(t) or _HOST_RE.match(t):
            continue
        raise NmapError(f"'{t}' isn't an IP, hostname, CIDR or range")
    return items


def parse_extra(raw: str) -> list[str]:
    if not (raw or "").strip():
        return []
    try:
        tokens = shlex.split(raw)
    except ValueError as e:
        raise NmapError(f"Advanced options: {e}")
    for i, tok in enumerate(tokens):
        flag = tok.split("=", 1)[0]
        if flag in _DENY_EXACT or (flag.startswith(_DENY_PREFIX) and flag.startswith("-")):
            raise NmapError(f"Advanced option {flag} isn't allowed here (no file input/output or random targets)")
        if flag == "--script" and i + 1 < len(tokens) and re.search(r"(^|,)\s*dos\b", tokens[i + 1]):
            raise NmapError("The 'dos' script category isn't allowed — it can knock services over")
        if flag.startswith("--script=") and re.search(r"(^|,)\s*dos\b", tok.split("=", 1)[1]):
            raise NmapError("The 'dos' script category isn't allowed — it can knock services over")
    return tokens


def build_args(profile: str, ports: str, timing: str, skip_ping: bool, extra: str) -> list[str]:
    if profile not in PROFILES:
        raise NmapError("Unknown scan type")
    p = PROFILES[profile]
    args = list(p["args"])
    ports = (ports or "").replace(" ", "") or p.get("default_ports", "")
    if ports:
        if p.get("ports") is False:
            raise NmapError(f"{p['label']} doesn't scan ports — clear the port list")
        if not _PORTS_RE.match(ports):
            raise NmapError("Ports look like 22,80,443 or 1-1024 (U: / T: prefixes allowed)")
        args = [a for a in args if a not in ("-F", "-p-")]
        if "--top-ports" in args:
            i = args.index("--top-ports")
            del args[i:i + 2]
        args += ["-p", ports]
    if timing:
        if timing not in TIMINGS:
            raise NmapError("Unknown timing")
        args.append(TIMINGS[timing])
    if skip_ping and "-sn" not in args:
        args.append("-Pn")
    args += parse_extra(extra)
    if profile == "custom" and not args:
        raise NmapError("A custom scan needs advanced options or ports")
    return args


# ── XML → JSON ─────────────────────────────────────────────────────────────────

def parse_xml(text: str) -> dict:
    root = ET.fromstring(text)
    hosts = []
    for h in root.findall("host"):
        status = (h.find("status").get("state") if h.find("status") is not None else "unknown")
        addrs = {a.get("addrtype"): a for a in h.findall("address")}
        ip_el = addrs.get("ipv4") or addrs.get("ipv6")
        mac_el = addrs.get("mac")
        ports = []
        for p in h.findall("ports/port"):
            st, svc = p.find("state"), p.find("service")
            ports.append({
                "port": int(p.get("portid")), "proto": p.get("protocol"),
                "state": st.get("state") if st is not None else "?", "reason": st.get("reason") if st is not None else "",
                "service": svc.get("name") if svc is not None else "",
                "product": " ".join(x for x in [svc.get("product"), svc.get("version"), f"({svc.get('extrainfo')})" if svc.get("extrainfo") else None] if x) if svc is not None else "",
                "tunnel": svc.get("tunnel") if svc is not None else None,
                "scripts": [{"id": s.get("id"), "output": (s.get("output") or "").strip()} for s in p.findall("script")],
            })
        hosts.append({
            "ip": ip_el.get("addr") if ip_el is not None else "?",
            "mac": mac_el.get("addr") if mac_el is not None else None,
            "vendor": mac_el.get("vendor") if mac_el is not None else None,
            "status": status,
            "hostnames": [n.get("name") for n in h.findall("hostnames/hostname") if n.get("name")],
            "ports": ports,
            "closed_summary": [{"state": e.get("state"), "count": int(e.get("count", 0))} for e in h.findall("ports/extraports")],
            "os": [{"name": m.get("name"), "accuracy": int(m.get("accuracy", 0))} for m in h.findall("os/osmatch")[:3]],
            "scripts": [{"id": s.get("id"), "output": (s.get("output") or "").strip()} for s in h.findall("hostscript/script")],
            "trace": [{"ttl": int(x.get("ttl", 0)), "ip": x.get("ipaddr"), "host": x.get("host"), "rtt": x.get("rtt")} for x in h.findall("trace/hop")],
            "distance": int(h.find("distance").get("value")) if h.find("distance") is not None else None,
        })
    fin = root.find("runstats/finished")
    hs = root.find("runstats/hosts")
    return {
        "hosts": hosts,
        "summary": fin.get("summary") if fin is not None else None,
        "hosts_up": int(hs.get("up", 0)) if hs is not None else sum(1 for h in hosts if h["status"] == "up"),
        "hosts_total": int(hs.get("total", 0)) if hs is not None else len(hosts),
    }


# ── Running ────────────────────────────────────────────────────────────────────

def recover_interrupted():
    """At startup: scans left 'running' by a restart are marked failed."""
    with Session(engine) as s:
        for scan in s.exec(select(NmapScan).where(NmapScan.status == "running")).all():
            scan.status, scan.error, scan.finished_at = "failed", "BaumLab restarted during the scan", datetime.utcnow()
            s.add(scan)
        s.commit()


def live_log(scan_id: int) -> Optional[str]:
    lines = _logs.get(scan_id)
    return "".join(lines) if lines is not None else None


async def start(profile: str, targets: list[str], args: list[str], user: str) -> NmapScan:
    if sum(1 for p in _procs.values() if p.returncode is None) >= MAX_RUNNING:
        raise NmapError(f"{MAX_RUNNING} scans are already running — wait for one or stop it")
    with Session(engine) as s:
        scan = NmapScan(profile=profile, targets=" ".join(targets), args=json.dumps(args), requested_by=user)
        s.add(scan)
        s.commit()
        s.refresh(scan)
        s.expunge(scan)
    _logs[scan.id] = []
    task = asyncio.create_task(_run(scan.id, targets, args))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
    return scan


async def _run(scan_id: int, targets: list[str], args: list[str]):
    fd, xml_path = tempfile.mkstemp(prefix="baumlab-nmap-", suffix=".xml")
    os.close(fd)
    log = _logs[scan_id]
    status, error, parsed, xml_text = "failed", None, None, None
    try:
        cmd = ["nmap", *args, "--stats-every", "15s", "-oX", xml_path, "--", *targets]
        log.append("$ " + " ".join(shlex.quote(c) for c in ["nmap", *args, *targets]) + "\n\n")
        proc = await asyncio.create_subprocess_exec(*cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
        _procs[scan_id] = proc
        size = 0
        while True:
            line = await proc.stdout.readline()
            if not line:
                break
            text = line.decode(errors="replace")
            if size < LOG_CAP:
                log.append(text)
                size += len(text)
        rc = await proc.wait()
        if getattr(proc, "_baumlab_cancelled", False):
            status, error = "cancelled", "Stopped"
        elif rc != 0:
            error = f"nmap exited with code {rc}" + (" — some scan types need root (the API container runs as root unless changed)" if "requires root" in "".join(log[-20:]) else "")
        else:
            status = "done"
        try:
            with open(xml_path, encoding="utf-8", errors="replace") as fh:
                xml_text = fh.read()
            if xml_text.strip():
                parsed = parse_xml(xml_text)
        except (OSError, ET.ParseError) as e:
            if status == "done":
                status, error = "failed", f"Couldn't read nmap's XML: {e}"
    except FileNotFoundError:
        error = "nmap isn't installed in the API container"
    except Exception as e:
        error = f"{type(e).__name__}: {e}"
    finally:
        proc = _procs.pop(scan_id, None)
        if proc is not None and proc.returncode is None:   # failed while reading its output
            try:
                proc.kill()
                await asyncio.wait_for(proc.wait(), 10)
            except (ProcessLookupError, asyncio.TimeoutError):
                pass
        try:
            os.remove(xml_path)
        except OSError:
            pass
        with Session(engine) as s:
            scan = s.get(NmapScan, scan_id)
            if scan:
                scan.status, scan.error, scan.finished_at = status, error, datetime.utcnow()
                scan.log = "".join(log)[:LOG_CAP]
                if parsed:
                    scan.result = json.dumps(parsed["hosts"])
                    scan.hosts_up, scan.hosts_total, scan.summary = parsed["hosts_up"], parsed["hosts_total"], parsed["summary"]
                    scan.open_ports = sum(1 for h in parsed["hosts"] for p in h["ports"] if p["state"] == "open")
                if xml_text and len(xml_text) <= XML_CAP:
                    scan.xml = xml_text
                s.add(scan)
                s.commit()
        _logs.pop(scan_id, None)


def cancel(scan_id: int) -> bool:
    proc = _procs.get(scan_id)
    if not proc or proc.returncode is not None:
        return False
    proc._baumlab_cancelled = True
    proc.terminate()
    return True


# ── Comparing two runs ─────────────────────────────────────────────────────────

def compare(current: list[dict], previous: list[dict]) -> dict:
    """What changed between two runs of the same scan: hosts appeared / gone, ports opened / closed."""
    def index(hosts):
        return {h["ip"]: {(p["port"], p["proto"]): p for p in h["ports"] if p["state"] == "open"}
                for h in hosts if h["status"] == "up"}
    cur, prev = index(current), index(previous)
    changes = {"new_hosts": sorted(set(cur) - set(prev)), "gone_hosts": sorted(set(prev) - set(cur)), "ports": []}
    for ip in sorted(set(cur) & set(prev)):
        opened = sorted(set(cur[ip]) - set(prev[ip]))
        closed = sorted(set(prev[ip]) - set(cur[ip]))
        changed = [k for k in set(cur[ip]) & set(prev[ip])
                   if (cur[ip][k].get("product") or "") != (prev[ip][k].get("product") or "") and cur[ip][k].get("product")]
        if opened or closed or changed:
            changes["ports"].append({
                "ip": ip,
                "opened": [{"port": p, "proto": pr, "service": cur[ip][(p, pr)]["service"]} for p, pr in opened],
                "closed": [{"port": p, "proto": pr, "service": prev[ip][(p, pr)]["service"]} for p, pr in closed],
                "changed": [{"port": p, "proto": pr, "before": prev[ip][(p, pr)]["product"], "after": cur[ip][(p, pr)]["product"]}
                            for p, pr in sorted(changed)],
            })
    return changes
