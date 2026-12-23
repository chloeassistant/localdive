"""The live session: it listens, acts and replies at the same time.

One thread owns the state and publishes every event, so events have one order. Everything that
takes time (voice set-up, models, a request, a spoken reply) runs on a thread of its own and
reports back through the inbox. A request that was cancelled cannot report anything any more.
"""

from __future__ import annotations

import itertools
import logging
import queue
import re
import threading
import time
from collections import deque
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

from localdive.interfaces import ModelError
from localdive.report import describe_error
from localdive.session.assistant import REMOTE
from localdive.session.events import Event, EventBus
from localdive.voice.commands import fixed_request, is_follow_up, without_echo, yes_or_no
from localdive.voice.models import format_size
from localdive.voice.setup import Part, VoiceSetup, microphone_unavailable

LISTEN_MODES = {"always", "push_to_talk", "off"}
BARGE_IN_MODES = {"auto", "always", "off"}
HISTORY_TURNS = 6
"""Earlier requests that a new one can refer to."""
DOWNLOAD, NOT_NOW = "Download", "Not now"
_LEVEL_SECONDS = 0.05
_ECHO_TAIL = 0.5
"""A reply is still in the air and in the buffers for this long after its last sound."""
# A sentence ends at whitespace, or at once in scripts that write none.
_SENTENCE_END = re.compile(r"(?<=[.!?…:])\s+|(?<=[。！？।؟])\s*|\s*\n\s*")
log = logging.getLogger(__name__)

Turn = dict[str, str]
"""An earlier request: ``request``, ``response`` and ``route``."""
OnModel = Callable[[dict[str, Any]], None]
Emit = Callable[[str, dict[str, Any]], None]
Confirm = Callable[[str, list[str]], str]


class Backend(Protocol):
    """Understands and carries out requests. Every method but cancel may take its time."""

    def preload(self, on_model: OnModel) -> None:
        """Load the models. on_model gets every model event, also those of later requests."""

    def route(self, text: str, turns: Sequence[Turn]) -> str:
        """act on the screen, show where something is, answer, or ask what is meant."""

    def run(
        self,
        text: str,
        route: str,
        turns: Sequence[Turn],
        emit: Emit,
        confirm: Confirm | None,
        cancelled: threading.Event,
    ) -> dict[str, Any]:
        """Act or show. emit reports command, result, pointer and say."""

    def answer(
        self, text: str, route: str, turns: Sequence[Turn], cancelled: threading.Event
    ) -> Iterable[str]:
        """Yield a reply, or the question that settles what the user means."""

    def cancel(self) -> None:
        """Stop the running task."""


class _Reply:
    """The spoken part of one response."""

    def __init__(self, response_id: str) -> None:
        self.response_id = response_id
        self.text = ""
        self.stopped = False
        self._sentences: queue.SimpleQueue[str | None] = queue.SimpleQueue()

    def add(self, sentence: str) -> None:
        self.text += f" {sentence}"
        self._sentences.put(sentence)

    def end(self) -> None:
        self._sentences.put(None)

    def stop(self) -> None:
        # The voice may not have started yet and would miss its own stop().
        self.stopped = True
        self._sentences.put(None)

    def __iter__(self) -> Iterator[str]:
        while (sentence := self._sentences.get()) is not None and not self.stopped:
            yield sentence


@dataclass(eq=False)
class _Request:
    response_id: str
    item_id: str
    text: str
    turns: tuple[Turn, ...] = ()
    route: str = ""
    response: str = ""
    unspoken: str = ""
    reply: _Reply | None = None
    done: bool = False
    cancelled: threading.Event = field(default_factory=threading.Event)


@dataclass(eq=False)
class _Question:
    id: str
    prompt: str
    options: list[str]
    request: _Request | None
    hints: dict[str, Any]
    asked: int = 0
    choice: str = ""
    answered: threading.Event = field(default_factory=threading.Event)


@dataclass(eq=False)
class _Speech:
    """What somebody says right now. It can be localdive itself when ``over`` is set."""

    item_id: str
    began: int
    over: _Reply | None
    is_user: bool = False


class DuplexSession:
    """Takes typed and spoken requests and publishes what happens on ``bus``.

    Typing works as soon as start() returns. Voice is loaded in the background, and a missing
    part of it is reported once as a ``notice``.
    """

    def __init__(
        self,
        *,
        backend: Backend,
        voice: VoiceSetup | None = None,
        listen_mode: str = "always",
        barge_in: str = "auto",
        reply_voice: bool = True,
        partial_transcripts: bool = True,
        can_ask: bool = True,
        bus: EventBus | None = None,
    ) -> None:
        if listen_mode not in LISTEN_MODES:
            raise ValueError(f"listen_mode must be one of {sorted(LISTEN_MODES)}")
        if barge_in not in BARGE_IN_MODES:
            raise ValueError(f"barge_in must be one of {sorted(BARGE_IN_MODES)}")
        self.backend = backend
        self.voice = voice
        self.listen_mode = listen_mode if voice is not None else "off"
        self.barge_in = barge_in
        self.reply_voice = reply_voice and voice is not None
        self.partial_transcripts = partial_transcripts
        self.can_ask = can_ask
        self.bus = bus or EventBus()

        self._inbox: queue.SimpleQueue[Callable[[], None] | None] = queue.SimpleQueue()
        self._thread: threading.Thread | None = None
        self._closing = threading.Event()
        self._state: dict[str, Any] = {}
        self._item_ids = itertools.count(1)
        self._response_ids = itertools.count(1)
        self._question_ids = itertools.count(1)
        self._order = itertools.count(1)

        self._voice_state = "off"
        self._listener: Any = None
        self._speaker: Any = None
        self._muted = False
        self._microphone_lost = False
        self._key_down = False
        self._level_at = 0.0
        self._speech: _Speech | None = None

        self._active: _Request | None = None
        self._waiting: deque[_Request] = deque()
        self._turns: deque[Turn] = deque(maxlen=HISTORY_TURNS)
        self._questions: list[_Question] = []

        self._replies: deque[_Reply] = deque()
        self._speaking: _Reply | None = None
        self._voice_busy = False
        self._last_reply: _Reply | None = None
        self._silent_since = 0.0

    # Called from any thread.

    def start(self) -> None:
        if self._thread is not None:
            return
        self._start_voice()
        self._publish_state()
        self._thread = threading.Thread(target=self._run, name="localdive-session", daemon=True)
        self._thread.start()
        self._in_background(self._preload)

    def stop(self) -> None:
        """End the session. A task that does not react to its cancellation is left behind."""
        if self._thread is None or self._closing.is_set():
            return
        self._post(self._end)
        self._thread.join(1.0)

    def submit_text(self, text: str) -> None:
        if clean := text.strip():
            self._post(self._typed, clean)

    def cancel(self) -> None:
        """Stop the running task, the spoken reply and everything that waits."""
        self._post(self._cancel)

    def answer_confirm(self, response_id: str, choice: str) -> None:
        self._post(self._clicked, response_id, choice)

    def set_mic_muted(self, muted: bool) -> None:
        self._post(self._mute, bool(muted))

    def set_reply_voice(self, enabled: bool) -> None:
        self._post(self._set_reply_voice, bool(enabled))

    def press(self) -> None:
        """The talk key went down."""
        self._post(self._talk_key, True)

    def release(self) -> None:
        self._post(self._talk_key, False)

    def set_shortcuts(
        self, shortcuts: Mapping[str, str], problems: Sequence[Exception] = ()
    ) -> None:
        """The shortcuts that work now, and what is wrong with one that was not free."""
        self._post(self._shortcuts, dict(shortcuts), tuple(problems))

    # The session thread.

    def _post(self, callback: Callable[..., None], *args: Any) -> None:
        self._inbox.put(lambda: callback(*args))

    def _run(self) -> None:
        while (callback := self._inbox.get()) is not None:
            try:
                callback()
            except Exception as error:
                # One broken event must not end the session.
                log.exception("the live session failed to handle an event")
                self._publish("error", message=describe_error(error))

    def _in_background(self, work: Callable[..., None], *args: Any) -> None:
        name = f"localdive{work.__name__}"
        threading.Thread(target=work, args=args, name=name, daemon=True).start()

    def _publish(self, event_type: str, **data: Any) -> None:
        self.bus.publish(Event(event_type, data))

    def _publish_state(self) -> None:
        listening = self._listener is not None and not self._muted and not self._microphone_lost
        if self.listen_mode == "push_to_talk":
            listening = listening and self._key_down
        request = self._active
        if request is None or request.done:
            request = self._waiting[0] if self._waiting else None
        acting = request is not None and request.route in {"act", "show"}
        state = {
            "listening": listening,
            "speaking": self._speaking is not None,
            "stopping": (
                (self._active is not None and self._active.cancelled.is_set())
                or (self._voice_busy and (self._speaking is None or self._speaking.stopped))
            ),
            "thinking": request is not None and not acting and not request.response,
            "acting": acting,
            "mic_muted": self._muted,
            "reply_voice": self.reply_voice,
            "voice": self._voice_state,
        }
        if state != self._state:
            self._state = state
            self._publish("session.state", **state)

    def _notice(self, error: Exception, code: str) -> None:
        """Tell the user one thing that does not work, with the way out."""
        values = getattr(error, "values", {})
        if isinstance(error, ModelError):
            values = {"kind": error.kind, **values}
        self._publish(
            "notice",
            code=getattr(error, "code", code),
            message=_explain(error),
            values=values,
        )

    def _shortcuts(self, shortcuts: dict[str, str], problems: Sequence[Exception]) -> None:
        self._publish("shortcuts", **shortcuts)
        for problem in problems:
            self._notice(problem, "hotkey")

    def _on_model(self, event: dict[str, Any]) -> None:
        self._post(lambda: self._publish("model", **event))

    def _preload(self) -> None:
        try:
            self.backend.preload(self._on_model)
        except Exception as error:
            log.warning("the models could not be loaded: %s", error)
            self._post(self._notice, error, "model")

    def _end(self) -> None:
        self._closing.set()
        self._cancel()
        for question in self._questions:
            question.answered.set()
        if self._listener is not None:
            self._listener.close()
            self._listener = None
        self._publish_state()
        self._inbox.put(None)

    # Voice set-up.

    def _start_voice(self) -> None:
        """Load the wanted parts that are not there yet, while typing works already."""
        parts: list[Part] = []
        if self.listen_mode != "off" and self._listener is None and not self._muted:
            parts.append("listen")
        if self.reply_voice and self._speaker is None:
            parts.append("reply")
        if parts and self._voice_state != "loading" and not self._closing.is_set():
            self._voice_state = "loading"
            self._in_background(self._load_voice, tuple(parts))

    def _load_voice(self, parts: tuple[Part, ...]) -> None:
        assert self.voice is not None
        try:
            missing = self.voice.missing(parts)
            if missing:
                size = format_size(sum(model.size for model in missing))
                choice = self._ask(
                    f"Voice needs its speech models. Download them now ({size})?",
                    [DOWNLOAD, NOT_NOW],
                    code="voice_download",
                    values={"size": size},
                )
                if choice == DOWNLOAD:
                    self.voice.download(parts, self._on_model)
                self.voice.require(parts)
        except Exception as error:
            self._post(self._voice_failed, parts, error)
        else:
            for part in parts:
                try:
                    loaded = (
                        self.voice.listener(
                            lambda kind, value: self._post(self._heard, kind, value),
                            self._on_model,
                            self.listen_mode == "always",
                        )
                        if part == "listen"
                        else self.voice.speaker(self._on_model)
                    )
                except Exception as error:
                    self._post(self._voice_failed, (part,), error)
                else:
                    self._post(self._voice_ready, part, loaded)
        self._post(self._voice_loaded)

    def _voice_ready(self, part: Part, loaded: Any) -> None:
        if part == "reply":
            self._speaker = loaded
        elif self._closing.is_set():
            loaded.close()
        else:
            self._listener = loaded
            if self._muted:
                loaded.mute(True)
            if self._key_down:
                loaded.hold(True)
        self._publish_state()

    def _voice_failed(self, parts: tuple[Part, ...], error: Exception) -> None:
        """Say it once and go on without. Unmuting or turning replies on tries again."""
        log.warning("voice is not available: %s", error)
        if "listen" in parts:
            self._muted = True
        if "reply" in parts:
            self.reply_voice = False
        self._notice(error, "voice")

    def _voice_loaded(self) -> None:
        deaf = self.listen_mode != "off" and self._listener is None
        self._voice_state = "unavailable" if deaf else "ready"
        self._start_voice()
        self._publish_state()

    def _mute(self, muted: bool) -> None:
        self._muted = muted
        self._speech = None
        if self._listener is not None:
            self._listener.mute(muted)
        self._start_voice()
        self._publish_state()
        self._speak_next()

    def _set_reply_voice(self, enabled: bool) -> None:
        self.reply_voice = enabled and self.voice is not None
        if not enabled:
            self._hush()
        self._start_voice()
        self._publish_state()

    def _talk_key(self, down: bool) -> None:
        if self.listen_mode != "push_to_talk" or down == self._key_down:
            return
        self._key_down = down
        if down:
            self._hush()
            if self._listener is None:
                self._mute(False)  # Tries the voice set-up again.
        if self._listener is not None and not self._muted:
            self._listener.hold(down)
        self._publish_state()

    # What the microphone hears.

    def _heard(self, kind: str, value: Any) -> None:
        if kind == "microphone":
            self._microphone_lost = bool(value)
            if value:
                self._speech = None
                self._notice(microphone_unavailable(value), "microphone")
            self._publish_state()
            self._speak_next()
        elif self._muted:
            return
        elif kind == "level":
            now = time.monotonic()
            if now - self._level_at >= _LEVEL_SECONDS:
                self._level_at = now
                self._publish("input_audio.level", rms=value)
        elif kind == "start":
            self._somebody_speaks()
        elif self._speech is not None:
            speech = self._speech
            if kind == "final":
                self._speech = None
            text = self._from_the_user(speech, value)
            if text and not speech.is_user:
                self._the_user_speaks(speech)
            if kind == "partial" and text:
                if self.partial_transcripts:
                    self._publish("transcript.partial", item_id=speech.item_id, text=text)
                if fixed_request(text) == "stop":
                    self._cancel()
            elif kind == "final":
                if speech.is_user:
                    self._publish("input_audio.speech_stopped", item_id=speech.item_id)
                if text:
                    self._publish("transcript.final", item_id=speech.item_id, text=text)
                    self._accept(speech.item_id, text, speech.began)
                self._speak_next()

    def _somebody_speaks(self) -> None:
        over = self._speaking
        if over is None and time.monotonic() - self._silent_since < _ECHO_TAIL:
            over = self._last_reply
        speech = _Speech(f"item-{next(self._item_ids)}", next(self._order), over)
        self._speech = speech
        if over is None or self.barge_in == "always" or self._key_down:
            speech.over = None
            self._the_user_speaks(speech)

    def _the_user_speaks(self, speech: _Speech) -> None:
        speech.is_user = True
        self._publish("input_audio.speech_started", item_id=speech.item_id)
        self._hush()

    def _from_the_user(self, speech: _Speech, heard: str) -> str:
        """The part of a transcript that localdive did not say itself."""
        if speech.over is None:
            return heard
        return "" if self.barge_in == "off" else without_echo(heard, speech.over.text)

    # Requests.

    def _typed(self, text: str) -> None:
        item_id = f"item-{next(self._item_ids)}"
        self._publish("input_text", item_id=item_id, text=text)
        self._accept(item_id, text, next(self._order))

    def _accept(self, item_id: str, text: str, began: int) -> None:
        """Decide what new text does to what is going on."""
        meaning = fixed_request(text)
        if meaning == "clear":
            self._publish("drawings.clear")
            return
        if meaning is not None:
            self._cancel()
            if meaning == "new":
                self._turns.clear()
                self._publish("drawings.clear")
            return
        answer = yes_or_no(text)
        question = self._open_question(began)
        if question is not None:
            named = [option for option in question.options if option.casefold() == text.casefold()]
            if named or answer is not None:
                self._answer(question, named[0] if named else question.options[not answer])
                return
        runs = self._active is not None and not self._active.done
        if (runs or self._waiting) and not is_follow_up(text):
            self._cancel(discard_speech=False)
            if answer is False:
                return  # A plain "no" means that this was not wanted.
        self._hush()
        self._waiting.append(_Request(f"response-{next(self._response_ids)}", item_id, text))
        self._next_request()

    def _next_request(self) -> None:
        # A cancelled task may still hold the mouse, so the next one waits until it has ended.
        if self._active is None and self._waiting and not self._closing.is_set():
            self._active = self._waiting.popleft()
            self._active.turns = tuple(self._turns)
            reset_stop = getattr(self.backend, "reset_stop", None)
            if reset_stop is not None:
                reset_stop()
            self._in_background(self._work, self._active)
        self._publish_state()

    def _cancel(self, *, discard_speech: bool = True) -> None:
        """End what runs and drop what waits. Both stay in the conversation."""
        # A late recognition correction must not turn a stopped utterance into a new task.
        if discard_speech and self._speech is not None:
            speech, self._speech = self._speech, None
            if speech.is_user:
                self._publish("input_audio.speech_stopped", item_id=speech.item_id)
        self._hush()
        dropped = list(self._waiting)
        self._waiting.clear()
        request = self._active
        if request is not None and not request.done:
            request.cancelled.set()
            self.backend.cancel()
            for question in self._questions:
                if question.request is request:
                    question.answered.set()
            self._remember(request, f"(Stopped before it was finished.) {request.response}".strip())
            self._finish(request, "cancelled")
        for request in dropped:
            self._remember(request, "(Stopped before it was started.)")
        self._publish_state()

    def _work(self, request: _Request) -> None:
        """Carry out one request on its own thread."""

        def report(callback: Callable[..., None], *args: Any) -> None:
            self._post(lambda: None if request.done else callback(request, *args))

        def confirm(prompt: str, options: list[str]) -> str:
            return self._ask(prompt, options, request)

        def emit(kind: str, data: dict[str, Any]) -> None:
            report(self._progress, kind, data)

        text, turns, cancelled = request.text, request.turns, request.cancelled
        try:
            route = self.backend.route(text, turns)
            report(self._routed, route)
            if cancelled.is_set():
                pass
            elif route in {"act", "show"}:
                ask = confirm if self.can_ask else None
                report(self._ran, self.backend.run(text, route, turns, emit, ask, cancelled))
            else:
                for chunk in self.backend.answer(text, route, turns, cancelled):
                    if cancelled.is_set():
                        break
                    report(self._wrote, chunk)
                report(self._answered)
        except Exception as error:
            log.warning("the request failed", exc_info=error)
            report(self._failed, error)
        self._post(self._ended)

    def _ended(self) -> None:
        self._active = None
        self._next_request()

    def _routed(self, request: _Request, route: str) -> None:
        request.route = route
        self._publish(
            "response.created",
            response_id=request.response_id,
            item_id=request.item_id,
            route="answer" if route == REMOTE else route,
        )
        self._publish_state()

    def _progress(self, request: _Request, kind: str, data: dict[str, Any]) -> None:
        response_id = request.response_id
        if kind == "command":
            self._publish("computer.commands", response_id=response_id, commands=[data])
        elif kind == "result":
            self._publish("computer.command.results", response_id=response_id, results=[data])
            self._publish("pointer.hide")
        elif kind == "pointer":
            self._publish("pointer.show", **data)
        elif kind == "say":
            self._show(request, f"{data['text']}\n")
            self._say(request, data["text"])
            self._end_reply(request)

    def _ran(self, request: _Request, result: dict[str, Any]) -> None:
        ok, code = result.get("ok"), result.get("code")
        summary = str(result.get("summary") or "Done")
        details = []
        if not ok:
            details = [result.get("reason"), "" if code == "needs_user" else result.get("fix")]
        self._show(request, " ".join([summary, *(str(detail) for detail in details if detail)]))
        self._say(request, summary)
        if ok:
            status = "completed"
        elif code == "needs_user":
            status = "asked"
        else:
            status = "cancelled" if code in {"stopped", "declined"} else "failed"
        self._complete(request, status)

    def _wrote(self, request: _Request, text: str) -> None:
        """A piece of an answer. Every sentence is spoken as soon as it is complete."""
        self._show(request, text)
        *sentences, request.unspoken = _SENTENCE_END.split(request.unspoken + text)
        for sentence in sentences:
            self._say(request, sentence)

    def _show(self, request: _Request, text: str) -> None:
        request.response += text
        self._publish("response.text.delta", response_id=request.response_id, delta=text)
        self._publish_state()

    def _answered(self, request: _Request) -> None:
        self._complete(request, "asked" if request.route == "ask" else "completed")

    def _failed(self, request: _Request, error: Exception) -> None:
        if not request.route:
            self._routed(request, "answer")
        self._show(request, _explain(error))
        self._say(request, describe_error(error))
        self._complete(request, "failed")

    def _complete(self, request: _Request, status: str) -> None:
        self._say(request, request.unspoken)
        self._end_reply(request)
        self._publish(
            "response.text.done", response_id=request.response_id, text=request.response.strip()
        )
        self._remember(request, request.response.strip())
        self._finish(request, status)

    def _finish(self, request: _Request, status: str) -> None:
        request.done = True
        self._publish("response.done", response_id=request.response_id, status=status)
        self._publish_state()

    def _remember(self, request: _Request, response: str) -> None:
        if request.route == REMOTE:
            return  # What the remote assistant said never becomes context for local requests.
        self._turns.append({"request": request.text, "response": response, "route": request.route})

    # Questions to the user.

    def _ask(
        self, prompt: str, options: list[str], request: _Request | None = None, **hints: Any
    ) -> str:
        """Show a question and wait for the choice. Returns "" when nobody can or will answer.

        hints go into the event: a code and values for a translation of the prompt.
        """
        if not self.can_ask:
            return ""
        question = _Question(
            request.response_id if request else f"question-{next(self._question_ids)}",
            prompt,
            options,
            request,
            hints,
        )
        self._post(self._show_question, question)
        while not question.answered.wait(0.2):
            if self._closing.is_set():
                break
        self._post(self._drop_question, question)
        return question.choice

    def _show_question(self, question: _Question) -> None:
        if question.request is not None and question.request.done:
            question.answered.set()
            return
        question.asked = next(self._order)
        self._questions.append(question)
        self._publish(
            "confirm.request",
            response_id=question.id,
            prompt=question.prompt,
            options=question.options,
            **question.hints,
        )

    def _drop_question(self, question: _Question) -> None:
        if question in self._questions:
            self._questions.remove(question)
            self._publish("confirm.closed", response_id=question.id, choice=question.choice)

    def _open_question(self, began: int) -> _Question | None:
        """The question that text can answer. What was said before it appeared does not count."""
        for question in reversed(self._questions):
            if question.asked <= began and not question.answered.is_set():
                return question
        return None

    def _clicked(self, question_id: str, choice: str) -> None:
        for question in self._questions:
            if question.id == question_id:
                self._answer(question, choice)

    def _answer(self, question: _Question, choice: str) -> None:
        question.choice = choice
        question.answered.set()

    # Spoken replies.

    def _say(self, request: _Request, sentence: str) -> None:
        if not sentence.strip() or not self.reply_voice or self._speaker is None:
            return
        if request.reply is None or request.reply.stopped:
            request.reply = _Reply(request.response_id)
            self._replies.append(request.reply)
        request.reply.add(sentence.strip())
        self._speak_next()

    def _end_reply(self, request: _Request) -> None:
        if request.reply is not None:
            request.reply.end()
            request.reply = None

    def _speak_next(self) -> None:
        """Start the next reply, unless one is spoken or the user talks."""
        if self._voice_busy or not self._replies or self._speech is not None:
            return
        self._voice_busy = True
        self._speaking = self._last_reply = self._replies.popleft()
        self._publish("response.audio.started", response_id=self._speaking.response_id)
        self._publish_state()
        self._in_background(self._speak, self._speaking)

    def _speak(self, reply: _Reply) -> None:
        error = None
        try:
            self._speaker.speak(reply)
        except Exception as failed:
            error = failed
        self._post(self._spoken, reply, error)

    def _spoken(self, reply: _Reply, error: Exception | None) -> None:
        self._voice_busy = False
        if error is not None:
            self.reply_voice = False
            self._notice(error, "speaker")
        if self._speaking is reply:
            self._silent("interrupted" if reply.stopped else "done")
        self._publish_state()
        self._speak_next()

    def _hush(self) -> None:
        """Silence the voice and forget what it still wanted to say."""
        for reply in self._replies:
            reply.stop()
        self._replies.clear()
        if self._speaking is not None and not self._speaking.stopped:
            self._speaking.stop()
            try:
                self._speaker.stop()
            except Exception as error:
                # Still cancel work. Only the playback thread can confirm silence now.
                self._notice(error, "speaker")
                self._publish_state()
            else:
                self._silent("interrupted")

    def _silent(self, reason: str) -> None:
        assert self._speaking is not None
        self._publish(
            "response.audio.stopped", response_id=self._speaking.response_id, reason=reason
        )
        self._speaking = None
        self._silent_since = time.monotonic()
        self._publish_state()


def _explain(error: Exception) -> str:
    fix = error.fix if isinstance(error, ModelError) else ""
    return f"{describe_error(error)} {fix}".strip()


def create_local_session(
    config: dict[str, Any],
    *,
    listen_mode: str | None = None,
    reply_voice: bool | None = None,
    can_ask: bool = True,
) -> DuplexSession:
    """Build the session for this computer. Nothing is loaded before its start()."""
    from localdive import api
    from localdive.session.assistant import RemoteAssistant
    from localdive.session.backend import LocalBackend

    runtime = api._get_runtime()
    listen, reply = config.get("listen", {}), config.get("reply", {})
    return DuplexSession(
        backend=LocalBackend(runtime, RemoteAssistant.from_env()),
        voice=runtime.get_voice(),
        listen_mode=listen_mode or str(listen.get("mode", "always")),
        barge_in=str(listen.get("barge_in", "auto")),
        reply_voice=bool(reply.get("voice", True)) if reply_voice is None else reply_voice,
        partial_transcripts=bool(listen.get("partial_transcripts", True)),
        can_ask=can_ask,
    )
