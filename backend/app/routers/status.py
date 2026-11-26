import json
from fastapi import APIRouter, Depends
from sqlmodel import Session, select
from datetime import datetime
from ..models.monitor import MonitorTarget, MonitorResult
from ..models.portainer import ContainerSnapshot
from ..database import get_session

# No auth dependency — this route is intentionally public
router = APIRouter(prefix="/api/status", tags=["status"])


def _docker_ports(session: Session) -> dict:
    """(host, published port) → {private, proto} from the last Portainer poll.

    Lets the status page say what a checked port maps to inside its container.
    Container names are deliberately left out of the public answer.
    """
    out = {}
    for c in session.exec(select(ContainerSnapshot)).all():
        if not c.host or not c.ports:
            continue
        try:
            ports = json.loads(c.ports)
        except ValueError:
            continue
        for p in ports:
            if p.get("public"):
                out.setdefault((c.host.lower(), int(p["public"])), {"private": p.get("private"), "proto": p.get("proto", "tcp")})
    return out


@router.get("/public")
def public_status(session: Session = Depends(get_session)):
    """
    Public endpoint — no authentication required.
    Returns the enabled monitors marked public, with their latest check result and port
    mapping (checked port, external port, container port). Hosts and errors stay private.
    """
    targets = session.exec(
        select(MonitorTarget)
        .where(MonitorTarget.enabled == True, MonitorTarget.public == True)  # noqa: E712
        .order_by(MonitorTarget.name)
    ).all()
    docker = _docker_ports(session)

    items = []
    for t in targets:
        latest = session.exec(
            select(MonitorResult)
            .where(MonitorResult.target_id == t.id)
            .order_by(MonitorResult.checked_at.desc())
            .limit(1)
        ).first()
        mapped = docker.get(((t.host or "").lower(), t.port)) if t.port else None

        items.append({
            "id":            t.id,
            "name":          t.name,
            "protocol":      t.protocol,
            "port":          t.port,
            "external_port": t.external_port,
            "container_port": mapped["private"] if mapped else None,
            "container_proto": mapped["proto"] if mapped else None,
            "is_up":         latest.is_up      if latest else None,
            "latency_ms":    latest.latency_ms if latest else None,
            "checked_at":    latest.checked_at.isoformat() if latest else None,
        })

    total   = len(items)
    up      = sum(1 for i in items if i["is_up"] is True)
    down    = sum(1 for i in items if i["is_up"] is False)
    unknown = total - up - down

    if total == 0 or unknown == total:
        overall = "unknown"
    elif down == 0:
        overall = "operational"
    elif down == total:
        overall = "outage"
    else:
        overall = "degraded"

    return {
        "overall":      overall,
        "total":        total,
        "up":           up,
        "down":         down,
        "unknown":      unknown,
        "generated_at": datetime.utcnow().isoformat(),
        "monitors":     items,
    }
