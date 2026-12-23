"""An optional remote text assistant, reached through a local Unix socket.

It is off unless LOCALDIVE_ASSISTANT_SOCKET holds an absolute path. The assistant receives the
text of one request and nothing else. Its reply is shown and spoken, and never carried out.
"""

from __future__ import annotations

import logging
import os
import queue
import re
import socket
import threading
import unicodedata
from collections.abc import Iterator
from contextlib import suppress

import httpx

ENV = "LOCALDIVE_ASSISTANT_SOCKET"
REMOTE = "remote"
"""The route of a request for the assistant. The session shows it as an answer."""
UNAVAILABLE = "The remote assistant is not available."
_URL = "http://localhost/ask"
_TIMEOUT = httpx.Timeout(connect=3.0, read=60.0, write=5.0, pool=3.0)
_POLL = 0.1
log = logging.getLogger(__name__)

# Lower case and without accents, so that Chloé, Clóe and CHLOE are all chloe or cloe.
_NAMES = {"chloe", "cloe", "assistente"}
_GREETINGS = {"ei", "hey", "oi", "ola", "ok"}
_ANALYSIS = re.compile(
    r"^(?:(?:por favor|pode|poderia|voce pode) )?"
    r"(?:compar(?:a|e|ar)|analis(?:a|e|ar)|investig(?:a|ue|ar))\b"
)
_MEMORY = re.compile(
    r"^o que (?:a gente |nos )?"
    r"(?:decidimos|combinamos|falamos|conversamos|discutimos|definimos|resolvemos)\b"
)
# A request that points at the screen needs the screen, so it stays on this computer.
_SCREEN = re.compile(
    r"\b(?:isso|isto|aquilo|esse|essa|esses|essas|este|esta|estes|estas|aquele|aquela|aqui|ali"
    r"|tela|janela|pagina|aba|botao|campo)\b"
)


class AssistantUnavailable(Exception):
    """The assistant gave no answer. The message is safe to show and to speak."""


def wants_assistant(text: str) -> bool:
    """True for a call by name, and for an analysis or memory question in Portuguese.

    Only the start of a request counts, so typing or dictating such words never calls it.
    """
    letters = unicodedata.normalize("NFKD", text.casefold())
    words = re.findall(r"\w+", "".join(c for c in letters if not unicodedata.combining(c)))
    plain = " ".join(words)
    called = words[1:] if words[:1] and words[0] in _GREETINGS else words
    if called[:1] and called[0] in _NAMES:
        return True
    asks = _ANALYSIS.match(plain) or _MEMORY.match(plain)
    return bool(asks) and not _SCREEN.search(plain)


class RemoteAssistant:
    def __init__(self, socket_path: str) -> None:
        self._path = socket_path

    @classmethod
    def from_env(cls) -> RemoteAssistant | None:
        path = os.environ.get(ENV, "")
        if path and not os.path.isabs(path):
            log.warning("%s must be an absolute path, so the remote assistant stays off", ENV)
            return None
        return cls(path) if path else None

    def ask(self, text: str, cancelled: threading.Event) -> Iterator[str]:
        """Yield the reply as it arrives, and nothing once ``cancelled`` is set.

        Raises AssistantUnavailable when there is no valid answer. The wait for the network runs
        on its own thread, so a cancelled request ends at once even while the assistant is silent.
        """
        if cancelled.is_set():
            return
        pieces: queue.SimpleQueue[str | Exception | None] = queue.SimpleQueue()
        connection: list[socket.socket] = []
        threading.Thread(
            target=self._read,
            args=(text, pieces, connection, cancelled),
            name="localdive-assistant",
            daemon=True,
        ).start()
        try:
            while not cancelled.is_set():
                try:
                    piece = pieces.get(timeout=_POLL)
                except queue.Empty:
                    continue
                if piece is None:
                    return
                if isinstance(piece, Exception):
                    raise piece
                yield piece
        finally:
            # close() would leave the blocked read waiting. shutdown() ends it at once.
            for open_socket in connection:
                with suppress(OSError):
                    open_socket.shutdown(socket.SHUT_RDWR)

    def _read(
        self,
        text: str,
        pieces: queue.SimpleQueue[str | Exception | None],
        connection: list[socket.socket],
        cancelled: threading.Event,
    ) -> None:
        try:
            # trust_env=False: no proxy, no netrc login and no certificate from the environment.
            transport = httpx.HTTPTransport(uds=self._path, trust_env=False)
            with (
                httpx.Client(
                    transport=transport, trust_env=False, follow_redirects=False, timeout=_TIMEOUT
                ) as client,
                client.stream("POST", _URL, json={"text": text}) as response,
            ):
                kind = response.headers.get("content-type", "").replace(" ", "").lower()
                if response.status_code != 200 or kind not in {
                    "text/plain",
                    "text/plain;charset=utf-8",
                }:
                    raise ValueError(f"status {response.status_code}, content type {kind!r}")
                connection.append(response.extensions["network_stream"].get_extra_info("socket"))
                answered = False
                for piece in response.iter_text():
                    if cancelled.is_set():
                        return
                    answered = answered or bool(piece.strip())
                    pieces.put(piece)
                if not answered:
                    raise ValueError("empty answer")
        except Exception as error:
            if not cancelled.is_set():
                log.warning("the remote assistant gave no answer: %r", error)
            pieces.put(AssistantUnavailable(UNAVAILABLE))
        else:
            pieces.put(None)
