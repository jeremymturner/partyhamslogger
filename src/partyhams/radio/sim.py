"""A simulated radio for practice and UI work — no hardware, never transmits.

:class:`SimRadio` behaves like a minimal CAT rig: it has a VFO, a mode, a keyer
speed, and "sends" CW by going into TX for as long as the text would really take
at that speed (standard PARIS timing), then dropping back to RX. Queued sends
play back to back, and :meth:`stop_tx` aborts them like a real Esc.

It is driven from the UI (the Simulated Radio window) rather than a terminal:
anything that changes its state notifies the ``listeners`` callbacks, so a panel
can show the VFO and the TX lamp live. Qt-free, like the other backends.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections import deque
from collections.abc import Callable

from partyhams.core.models import Mode
from partyhams.radio.base import Capability, Radio, RadioState

DEFAULT_FREQ_HZ = 14_025_000
DEFAULT_WPM = 28
MIN_WPM, MAX_WPM = 5, 60

# International Morse; prosigns/punctuation a contest macro is likely to use.
_MORSE: dict[str, str] = {
    "A": ".-", "B": "-...", "C": "-.-.", "D": "-..", "E": ".", "F": "..-.",
    "G": "--.", "H": "....", "I": "..", "J": ".---", "K": "-.-", "L": ".-..",
    "M": "--", "N": "-.", "O": "---", "P": ".--.", "Q": "--.-", "R": ".-.",
    "S": "...", "T": "-", "U": "..-", "V": "...-", "W": ".--", "X": "-..-",
    "Y": "-.--", "Z": "--..",
    "0": "-----", "1": ".----", "2": "..---", "3": "...--", "4": "....-",
    "5": ".....", "6": "-....", "7": "--...", "8": "---..", "9": "----.",
    "/": "-..-.", "?": "..--..", ".": ".-.-.-", ",": "--..--", "=": "-...-",
    "+": ".-.-.", "-": "-....-",
}  # fmt: skip


def cw_units(text: str) -> int:
    """Length of ``text`` in Morse dit units (dit 1, dah 3, element gap 1,
    letter gap 3, word gap 7). Unknown characters are skipped."""
    total = 0
    for word in text.upper().split():
        letters = [_MORSE[c] for c in word if c in _MORSE]
        if not letters:
            continue
        if total:
            total += 7  # word gap
        for i, code in enumerate(letters):
            if i:
                total += 3  # letter gap
            total += sum(1 if el == "." else 3 for el in code) + len(code) - 1
    return total


def cw_seconds(text: str, wpm: int) -> float:
    """How long ``text`` takes to send at ``wpm`` (PARIS: a dit is 1.2/wpm s)."""
    return cw_units(text) * 1.2 / max(1, wpm)


class SimRadio(Radio):
    """A pretend rig: VFO + mode + keyer that only ever pretends to transmit."""

    backend_id = "sim"
    backend_name = "Simulated radio"
    keyer_wpm_range = (MIN_WPM, MAX_WPM)

    def __init__(self, freq_hz: int = DEFAULT_FREQ_HZ, mode: Mode = Mode.CW) -> None:
        self.freq_hz = freq_hz
        self.mode = mode
        self.wpm = DEFAULT_WPM
        self.ptt = False  # manual PTT (phone), independent of CW sending
        #: The CW text currently "on the air", or "" when not sending.
        self.sending = ""
        #: Called with no arguments whenever any visible state changes.
        self.listeners: list[Callable[[], None]] = []
        self._queue: deque[tuple[str, int]] = deque()
        self._task: asyncio.Task | None = None

    # ------------------------------------------------------------------ #
    @property
    def capabilities(self) -> Capability:
        return (
            Capability.FREQUENCY
            | Capability.MODE
            | Capability.PTT
            | Capability.SEND_CW
            | Capability.KEYER_SPEED
            | Capability.RIT_XIT
        )

    @property
    def transmitting(self) -> bool:
        return self.ptt or bool(self.sending)

    def _changed(self) -> None:
        for listener in list(self.listeners):
            listener()

    # ------------------------------------------------------------------ #
    async def connect(self) -> None:
        return None

    async def disconnect(self) -> None:
        await self.stop_tx()

    async def read_state(self) -> RadioState:
        return RadioState(freq_hz=self.freq_hz, mode=self.mode, ptt=self.transmitting, wpm=self.wpm)

    async def set_frequency(self, freq_hz: int) -> None:
        self.tune(freq_hz)

    async def set_mode(self, mode: Mode) -> None:
        self.set_mode_now(mode)

    async def set_ptt(self, on: bool) -> None:
        self.set_ptt_now(on)

    async def read_wpm(self) -> int | None:
        return self.wpm

    async def set_wpm(self, wpm: int) -> None:
        self.set_wpm_now(wpm)

    async def set_rit(self, offset_hz: int) -> None:
        # The offset itself lives in Radio._rit_hz (see rit_hz); just tell listeners.
        self._changed()

    async def send_cw(self, text: str, wpm: int | None = None) -> None:
        """Queue ``text`` and return at once (as real keyers do); it "plays" in
        the background, holding TX for its real on-air duration."""
        text = " ".join(text.split())
        if not text:
            return
        self._queue.append((text, wpm or self.wpm))
        if self._task is None or self._task.done():
            first = self._start_next()  # TX lights now, not on the next loop tick
            self._task = asyncio.get_running_loop().create_task(self._play(first))

    async def stop_tx(self) -> None:
        self._queue.clear()
        task, self._task = self._task, None
        if task is not None and not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        changed = bool(self.sending) or self.ptt
        self.sending = ""
        self.ptt = False
        if changed:
            self._changed()

    def _start_next(self) -> float:
        """Put the next queued text on the air; return its duration."""
        text, wpm = self._queue.popleft()
        self.sending = text
        self._changed()
        return cw_seconds(text, wpm)

    async def _play(self, first: float) -> None:
        try:
            await asyncio.sleep(first)
            while self._queue:
                await asyncio.sleep(self._start_next())
        finally:
            if self.sending:
                self.sending = ""
                self._changed()

    # ------------------------------------------------------------------ #
    # Synchronous controls for the UI panel (front-panel knobs).
    # ------------------------------------------------------------------ #
    def tune(self, freq_hz: int) -> None:
        freq_hz = max(100_000, int(freq_hz))
        if freq_hz != self.freq_hz:
            self.freq_hz = freq_hz
            self._changed()

    def set_mode_now(self, mode: Mode) -> None:
        if mode != self.mode:
            self.mode = mode
            self._changed()

    def set_ptt_now(self, on: bool) -> None:
        if on != self.ptt:
            self.ptt = on
            self._changed()

    def set_wpm_now(self, wpm: int) -> None:
        wpm = max(MIN_WPM, min(MAX_WPM, int(wpm)))
        if wpm != self.wpm:
            self.wpm = wpm
            self._changed()
