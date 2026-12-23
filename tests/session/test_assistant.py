"""The opt-in remote assistant: who calls it, what it receives and how it fails."""

from __future__ import annotations

import json
import os
import queue
import socket
import tempfile
import threading
import time
from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import pytest

from localdive import api
from localdive.events import EventBus
from localdive.safety.killswitch import KillSwitch
from localdive.session.assistant import (
    ENV,
    REMOTE,
    AssistantUnavailable,
    RemoteAssistant,
    wants_assistant,
)
from localdive.session.backend import LocalBackend
from localdive.session.duplex import DuplexSession
from localdive.session.events import Event

UNAVAILABLE = "The remote assistant is not available."


class FakeAssistant:
    """The remote assistant on a Unix socket. It can also misbehave on purpose."""

    def __init__(self, path: str) -> None:
        self.path = path
        self.status = "200 OK"
        self.headers = {"Content-Type": "text/plain; charset=utf-8"}
        # The first chunk ends inside the letter á, as a network can cut it.
        self.chunks: list[bytes] | None = [b"Ol\xc3", b"\xa1, mun", b"do."]
        self.stall = False  # Keep the connection open after the chunks, until the client leaves.
        self.requests: list[tuple[list[str], bytes]] = []
        self.gone = threading.Event()
        self._listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self._listener.bind(path)
        self._listener.listen(4)
        threading.Thread(target=self._accept, daemon=True).start()

    def close(self) -> None:
        self._listener.close()

    def _accept(self) -> None:
        while True:
            try:
                connection, _ = self._listener.accept()
            except OSError:
                return
            threading.Thread(target=self._serve, args=(connection,), daemon=True).start()

    def _serve(self, connection: socket.socket) -> None:
        with connection:
            data = b""
            while b"\r\n\r\n" not in data:
                more = connection.recv(4096)
                if not more:
                    return
                data += more
            head, _, body = data.partition(b"\r\n\r\n")
            lines = head.decode().split("\r\n")
            lengths = [line for line in lines if line.startswith("Content-Length")]
            size = int(lengths[0].split(":")[1]) if lengths else 0
            while len(body) < size:
                body += connection.recv(4096)
            self.requests.append((lines, body))
            if self.chunks is None:
                return
            headers = "".join(f"{name}: {value}\r\n" for name, value in self.headers.items())
            connection.sendall(
                f"HTTP/1.1 {self.status}\r\n{headers}Transfer-Encoding: chunked\r\n\r\n".encode()
            )
            try:
                for chunk in self.chunks:
                    connection.sendall(f"{len(chunk):x}\r\n".encode() + chunk + b"\r\n")
                if not self.stall:
                    connection.sendall(b"0\r\n\r\n")
                    return
                while connection.recv(4096):
                    pass
            except OSError:
                pass  # The client left.
            self.gone.set()


@pytest.fixture
def assistant() -> Iterator[FakeAssistant]:
    if not hasattr(socket, "AF_UNIX"):
        pytest.skip("needs Unix sockets")
    # A short folder, because the path of a Unix socket may hold only about 100 bytes.
    with tempfile.TemporaryDirectory(prefix="ld") as folder:
        fake = FakeAssistant(os.path.join(folder, "a.sock"))
        yield fake
        fake.close()


def ask(path: str, text: str = "Chloe, oi", cancelled: threading.Event | None = None) -> str:
    return "".join(RemoteAssistant(path).ask(text, cancelled or threading.Event()))


# Who is called


@pytest.mark.parametrize(
    "text",
    [
        "Chloe, o que decidimos ontem?",
        "Clóe abre o terminal",
        "chloé compara isto com aquilo",
        "CLOE",
        "Ei Chloe, que horas são?",
        "Assistente Quante 8 + 6",
        "assistente, abre o terminal",
    ],
)
def test_a_call_by_name_goes_to_the_assistant(text: str) -> None:
    assert wants_assistant(text)


@pytest.mark.parametrize(
    "text",
    [
        "compara os resultados de ontem",
        "o que decidimos ontem?",
        "investiga por que falhou",
        "Pode analisar o log de ontem?",
    ],
)
def test_analysis_and_memory_questions_in_portuguese_go_without_a_name(text: str) -> None:
    assert wants_assistant(text)


@pytest.mark.parametrize(
    "text",
    [
        "abre o terminal",
        "clica em salvar",
        "stop",
        "sim",
        "compara isto com aquilo",
        "investiga por que essa página falhou",
        "analisa o que está na tela",
        "digita compara os resultados de ontem",
        "escreve o que decidimos ontem",
        "What did we decide yesterday?",
        "abre o chloe.txt",
    ],
)
def test_everything_else_stays_local(text: str) -> None:
    assert not wants_assistant(text)


def test_only_an_absolute_path_turns_it_on(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    monkeypatch.delenv(ENV, raising=False)
    assert RemoteAssistant.from_env() is None
    for value in ("", "relative/a.sock", "http://host:1/ask", "tcp://host:9"):
        monkeypatch.setenv(ENV, value)
        assert RemoteAssistant.from_env() is None
    monkeypatch.setenv(ENV, str(tmp_path / "a.sock"))
    assert RemoteAssistant.from_env() is not None


def runtime() -> Any:
    return SimpleNamespace(
        bus=EventBus(),
        stop=KillSwitch(),
        config={},
        get_decider=lambda: None,
        get_grounder=lambda: None,
        get_optional_brain=lambda: None,
    )


def test_without_a_socket_the_local_route_decides_everything(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked: list[str] = []
    monkeypatch.setattr(api, "route", lambda request, context="": asked.append(request) or "act")
    assert LocalBackend(runtime()).route("Chloe, o que decidimos ontem?", ()) == "act"
    assert asked == ["Chloe, o que decidimos ontem?"]


def test_a_call_is_routed_before_any_local_parser(monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[str] = []
    monkeypatch.setattr(api, "route", lambda request, context="": asked.append(request) or "act")
    backend = LocalBackend(runtime(), RemoteAssistant("/nowhere/a.sock"))
    assert backend.route("Assistente Quante 8 + 6", ()) == REMOTE
    assert backend.route("Chloe, abre o terminal", ()) == REMOTE
    assert asked == []
    assert backend.route("abre o terminal", ()) == "act"
    assert asked == ["abre o terminal"]


# What the assistant receives


def test_the_assistant_gets_the_request_and_nothing_else(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any, assistant: FakeAssistant
) -> None:
    netrc = tmp_path / ".netrc"
    netrc.write_text("machine localhost login me password secret\n")
    netrc.chmod(0o600)
    monkeypatch.setenv("HOME", str(tmp_path))
    for name in ("HTTP_PROXY", "ALL_PROXY", "http_proxy", "all_proxy"):
        monkeypatch.setenv(name, "http://127.0.0.1:9")
    assert ask(assistant.path, "Assistente Quante 8 + 6") == "Olá, mundo."
    ((lines, body),) = assistant.requests
    assert lines[0] == "POST /ask HTTP/1.1"
    assert json.loads(body) == {"text": "Assistente Quante 8 + 6"}
    names = {line.split(":")[0].lower() for line in lines[1:]}
    assert not names & {"authorization", "cookie", "proxy-authorization"}


@pytest.mark.parametrize(
    "fault",
    ["missing", "hangs up", "status", "redirect", "html", "latin1", "empty"],
)
def test_every_failure_is_one_safe_message(fault: str, assistant: FakeAssistant) -> None:
    path = assistant.path
    if fault == "missing":
        path = os.path.join(os.path.dirname(path), "none.sock")
    elif fault == "hangs up":
        assistant.chunks = None
    elif fault == "status":
        assistant.status = "500 Internal Server Error"
    elif fault == "redirect":
        assistant.status = "302 Found"
        assistant.headers["Location"] = "http://localhost/elsewhere"
    elif fault == "html":
        assistant.headers["Content-Type"] = "text/html"
    elif fault == "latin1":
        assistant.headers["Content-Type"] = "text/plain; charset=latin-1"
    elif fault == "empty":
        assistant.chunks = []
    with pytest.raises(AssistantUnavailable) as error:
        ask(path)
    assert str(error.value) == UNAVAILABLE
    assert len(assistant.requests) <= 1  # a redirect is not followed


def test_cancelling_closes_the_connection_at_once(assistant: FakeAssistant) -> None:
    assistant.stall = True
    cancelled = threading.Event()
    pieces = RemoteAssistant(assistant.path).ask("Chloe, analisa o log", cancelled)
    assert next(pieces) == "Ol"
    cancelled.set()
    started = time.monotonic()
    assert list(pieces) == []
    assert assistant.gone.wait(1)
    assert time.monotonic() - started < 1


def test_a_request_that_was_cancelled_before_it_started_sends_nothing(
    assistant: FakeAssistant,
) -> None:
    cancelled = threading.Event()
    cancelled.set()
    assert ask(assistant.path, cancelled=cancelled) == ""
    time.sleep(0.05)
    assert assistant.requests == []


# In a live session


class Chat:
    def __init__(self, session: DuplexSession) -> None:
        self.session = session
        self.inbox = session.bus.subscribe()
        self.local: list[tuple[str, str]] = []  # What the agent on this computer was asked.

    def until(self, kind: str) -> list[Event]:
        events: list[Event] = []
        while True:
            try:
                events.append(self.inbox.get(timeout=3))
            except queue.Empty:
                pytest.fail(f"no {kind} after {[event.type for event in events]}")
            if events[-1].type == kind:
                return events

    def say(self, text: str) -> list[Event]:
        self.session.submit_text(text)
        return self.until("response.done")


@pytest.fixture
def chat(monkeypatch: pytest.MonkeyPatch, assistant: FakeAssistant) -> Iterator[Chat]:
    monkeypatch.setattr(api, "route", lambda request, context="": "act")
    local: list[tuple[str, str]] = []

    def run_task(goal: str, **options: Any) -> dict[str, Any]:
        local.append((goal, options["context"]))
        return {"ok": True, "summary": "Done"}

    monkeypatch.setattr(api, "run_task", run_task)
    backend = LocalBackend(runtime(), RemoteAssistant(assistant.path))
    session = DuplexSession(backend=backend, listen_mode="off", reply_voice=False)
    session.start()
    conversation = Chat(session)
    conversation.local = local
    yield conversation
    session.stop()


def test_a_remote_answer_is_an_answer_and_never_context_for_local_work(chat: Chat) -> None:
    events = chat.say("Chloe, o que decidimos ontem?")
    assert [e.data["route"] for e in events if e.type == "response.created"] == ["answer"]
    assert "".join(e.data["delta"] for e in events if e.type == "response.text.delta") == (
        "Olá, mundo."
    )
    assert events[-1].data["status"] == "completed"
    assert chat.local == []
    chat.say("abre o terminal")
    assert chat.local == [("abre o terminal", "")]


def test_an_assistant_that_is_down_is_said_once_and_nothing_runs_locally(
    chat: Chat, assistant: FakeAssistant
) -> None:
    assistant.chunks = None
    events = chat.say("Chloe, abre o terminal")
    assert events[-1].data["status"] == "failed"
    assert [e.data["text"] for e in events if e.type == "response.text.done"] == [UNAVAILABLE]
    assert chat.local == []
    assert len(assistant.requests) == 1


def test_stop_ends_a_remote_reply_and_the_next_request_goes_ahead(
    chat: Chat, assistant: FakeAssistant
) -> None:
    assistant.stall = True
    chat.session.submit_text("Chloe, analisa o log")
    chat.until("response.text.delta")
    chat.session.cancel()
    assert chat.until("response.done")[-1].data["status"] == "cancelled"
    assert assistant.gone.wait(1)
    chat.say("abre o terminal")
    assert chat.local == [("abre o terminal", "")]
