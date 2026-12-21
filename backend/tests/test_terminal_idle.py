"""
The terminal's idle timer: a session with output but no typing must stay open (an update
printing for an hour is not idle); one with neither must close. Uses a fake SSH connection.
"""
import asyncio
import time

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.database import create_db_and_tables
from app.routers import terminal
from app.services import ssh, terminal_relay


class FakeStdin:
    def write(self, data):
        pass


class FakeStdout:
    def __init__(self, chatty):
        self.chatty = chatty

    async def read(self, n):
        if self.chatty:
            await asyncio.sleep(0.1)
            return b"apt upgrade: still going\r\n"
        await asyncio.Event().wait()     # silent shell: blocks until the session is closed


class FakeProcess:
    def __init__(self, chatty):
        self.stdin, self.stdout = FakeStdin(), FakeStdout(chatty)

    def close(self):
        pass

    def change_terminal_size(self, cols, rows):
        pass


class FakeConn:
    def __init__(self, chatty):
        self.chatty = chatty

    async def create_process(self, **kwargs):
        return FakeProcess(self.chatty)

    def close(self):
        pass


def fake_connect(chatty):
    class Host:
        name = "fake-host"
        host_key = None

    async def connect(host_id, actor):
        return FakeConn(chatty), Host()
    return connect


def make_client():
    app = FastAPI()
    app.include_router(terminal.ws_router)
    return TestClient(app)


def ticket_url():
    return f"/api/terminal/ws/1?ticket={ssh.issue_ticket('admin', 1)}"


def setup_module(_):
    create_db_and_tables()


def test_output_keeps_websocket_session_open(monkeypatch):
    monkeypatch.setattr(terminal, "IDLE_TIMEOUT", 1.0)
    monkeypatch.setattr(ssh, "connect", fake_connect(chatty=True))
    with make_client().websocket_connect(ticket_url()) as ws:
        assert ws.receive_json()["type"] == "connected"
        # 25 chunks at 0.1 s each is ~2.5 s with no keystrokes, well past the 1 s idle limit:
        # every message must still be shell output, never a "closed" control message
        for _ in range(25):
            raw = ws.receive()
            assert raw.get("bytes"), f"session closed early: {raw}"


def test_silent_websocket_session_closes_when_idle(monkeypatch):
    monkeypatch.setattr(terminal, "IDLE_TIMEOUT", 1.0)
    monkeypatch.setattr(ssh, "connect", fake_connect(chatty=False))
    started = time.monotonic()
    with make_client().websocket_connect(ticket_url()) as ws:
        assert ws.receive_json()["type"] == "connected"
        closed = ws.receive_json()
    assert closed == {"type": "closed", "reason": "idle timeout"}
    assert time.monotonic() - started >= 1.0


def test_relay_output_counts_as_activity():
    class Stdout:
        def __init__(self):
            self.reads = 0

        async def read(self, n):
            self.reads += 1
            return b"x" if self.reads == 1 else b""

    class Proc:
        def __init__(self):
            self.stdout = Stdout()

        def close(self):
            pass

    class Conn:
        def close(self):
            pass

    relay = terminal_relay.Relay(id="t1", actor="admin", host_name="h", audit_id=1, conn=Conn(), process=Proc())
    relay.last_activity = 0.0
    ended = []
    asyncio.run(terminal_relay._pump(relay, lambda audit_id, reason: ended.append(reason)))
    assert relay.last_activity > 0.0
    assert ended == ["remote shell exited"]


def test_relay_idle_reason():
    now = time.monotonic()
    relay = terminal_relay.Relay(id="t2", actor="admin", host_name="h", audit_id=2, conn=None, process=None)
    relay.readers = 1
    relay.last_activity = now - 5
    assert terminal_relay.idle_reason(relay, now) is None                    # recent output: alive
    relay.last_activity = now - terminal_relay.IDLE_TIMEOUT - 1
    assert terminal_relay.idle_reason(relay, now) == "idle timeout"          # quiet for an hour
    relay.readers, relay.last_activity, relay.last_seen = 0, now, now - terminal_relay.READER_GRACE - 1
    assert terminal_relay.idle_reason(relay, now) == "browser closed"        # nobody reading any more
