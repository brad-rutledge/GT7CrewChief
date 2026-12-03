"""Text-to-speech output, running on a background thread.

Backends tried in order: pyttsx3 (Windows SAPI / macOS / espeak), then the
platform's command-line speech tool, then plain console output.
"""

from __future__ import annotations

import heapq
import itertools
import platform
import shutil
import subprocess
import sys
import threading
import time

from .engineer import Message, Priority


class _Backend:
    name = "console"

    def say(self, text: str) -> None:  # console backend: printing is done by Radio
        pass


class _Pyttsx3Backend(_Backend):
    name = "pyttsx3"

    def __init__(self, rate: int):
        import pyttsx3  # noqa: F401  (import check only; engine made on the speech thread)
        self.rate = rate
        self.engine = None

    def say(self, text: str) -> None:
        if self.engine is None:
            import pyttsx3
            self.engine = pyttsx3.init()
            self.engine.setProperty("rate", self.rate)
        self.engine.say(text)
        self.engine.runAndWait()


class _CommandBackend(_Backend):
    def __init__(self, name: str, argv_fn):
        self.name = name
        self.argv_fn = argv_fn

    def say(self, text: str) -> None:
        subprocess.run(self.argv_fn(text), check=False,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _pick_backend(rate: int, preferred: str | None) -> _Backend:
    if preferred == "console":
        return _Backend()
    if preferred in (None, "pyttsx3"):
        try:
            return _Pyttsx3Backend(rate)
        except Exception:
            if preferred == "pyttsx3":
                raise
    system = platform.system()
    if system == "Darwin" and shutil.which("say"):
        return _CommandBackend("say", lambda t: ["say", "-r", str(rate), t])
    if system == "Windows" and shutil.which("powershell"):
        def ps(t: str):
            safe = t.replace("'", "''")
            return ["powershell", "-NoProfile", "-Command",
                    "Add-Type -AssemblyName System.Speech; "
                    "(New-Object System.Speech.Synthesis.SpeechSynthesizer)"
                    f".Speak('{safe}')"]
        return _CommandBackend("powershell", ps)
    for tool in ("espeak-ng", "espeak"):
        if shutil.which(tool):
            return _CommandBackend(tool, lambda t, tool=tool: [tool, "-s", str(rate), t])
    if shutil.which("spd-say"):
        return _CommandBackend("spd-say", lambda t: ["spd-say", "-w", t])
    return _Backend()


class Radio:
    """Queues messages and speaks them one at a time, most urgent first.

    Stale low-priority messages are dropped so the driver never hears old news.
    """

    MAX_AGE_S = {Priority.INFO: 8.0, Priority.NORMAL: 20.0, Priority.URGENT: 60.0}

    def __init__(self, backend: str | None = None, rate: int = 185, echo: bool = True):
        self.backend = _pick_backend(rate, backend)
        self.echo = echo
        self._queue: list = []
        self._counter = itertools.count()
        self._cv = threading.Condition()
        self._stop = False
        self._thread = threading.Thread(target=self._run, name="radio", daemon=True)
        self._thread.start()

    def send(self, msg: Message) -> None:
        with self._cv:
            heapq.heappush(self._queue, (-int(msg.priority), next(self._counter), time.monotonic(), msg))
            self._cv.notify()

    def _run(self) -> None:
        while True:
            with self._cv:
                while not self._queue and not self._stop:
                    self._cv.wait()
                if self._stop and not self._queue:
                    return
                _, _, queued_at, msg = heapq.heappop(self._queue)
            if time.monotonic() - queued_at > self.MAX_AGE_S[msg.priority]:
                continue
            if self.echo:
                tag = {Priority.URGENT: "!!", Priority.NORMAL: ">>", Priority.INFO: " >"}[msg.priority]
                print(f"\n[radio {tag}] {msg.text}", file=sys.stderr, flush=True)
            try:
                self.backend.say(msg.text)
            except Exception as exc:  # never let audio problems kill the app
                print(f"[radio] speech failed ({exc}); falling back to console", file=sys.stderr)
                self.backend = _Backend()

    def close(self, drain: bool = True, timeout: float = 30.0) -> None:
        with self._cv:
            if not drain:
                self._queue.clear()
            self._stop = True
            self._cv.notify()
        self._thread.join(timeout)
