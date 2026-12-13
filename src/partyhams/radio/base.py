"""The radio backend interface and shared types.

Backends are async (CAT I/O is inherently I/O-bound and we run on an asyncio loop
bridged to Qt via qasync). A backend advertises its :class:`Capability` set so the
UI can disable controls a given rig/backend can't do (e.g. no sub-receiver).
"""

from __future__ import annotations

import enum
from abc import ABC, abstractmethod
from dataclasses import dataclass

from partyhams.core.models import Mode


class Capability(enum.Flag):
    """What a backend/rig can do. Combined with ``|``; tested with ``in``."""

    NONE = 0
    FREQUENCY = enum.auto()
    MODE = enum.auto()
    VFO_AB = enum.auto()
    SPLIT = enum.auto()
    PTT = enum.auto()
    S_METER = enum.auto()
    RIT_XIT = enum.auto()
    SEND_CW = enum.auto()
    KEYER_SPEED = enum.auto()  # read/set the CW keyer speed (WPM) without keying
    SUB_RECEIVER = enum.auto()  # Flex slices / IC-7610 dual receive
    SPECTRUM = enum.auto()


#: Largest RIT offset we command (Icom CI-V carries ±9.999 kHz; Flex allows more).
RIT_MAX_HZ = 9999


class RadioUnsupported(Exception):
    """Raised when a backend is asked to do something it doesn't support."""


@dataclass
class RadioState:
    """A snapshot of the radio's relevant state."""

    freq_hz: int = 0
    mode: Mode = Mode.CW
    vfo: str = "A"
    split: bool = False
    ptt: bool = False
    s_meter_db: int | None = None  # dB relative to S9, if available
    wpm: int | None = None  # CW keyer speed, if the backend reports it (else None)


class Radio(ABC):
    """Abstract CAT backend. One instance controls one radio."""

    #: Stable backend id, e.g. ``"hamlib"``.
    backend_id: str = ""
    #: Human-readable backend name.
    backend_name: str = ""
    #: The (min, max) WPM the rig's keyer accepts, if narrower than the logger's
    #: range; a speed outside it is clamped by the rig. None = no known limit.
    keyer_wpm_range: tuple[int, int] | None = None

    # The receiver's RIT offset as we last knew it. Adjustments step from this
    # cache (updated before any await) so rapid key auto-repeat never loses a step;
    # backends resync it from the rig via _sync_rit() when no RIT command is in flight.
    _rit_hz: int = 0
    _rit_inflight: int = 0

    @property
    @abstractmethod
    def capabilities(self) -> Capability:
        """The capability set for this backend/connection."""

    def supports(self, cap: Capability) -> bool:
        return cap in self.capabilities

    def description(self) -> str:
        """A short human-readable identity for status display (e.g. in the UI)."""
        return self.backend_name

    @abstractmethod
    async def connect(self) -> None:
        """Open the connection to the radio."""

    @abstractmethod
    async def disconnect(self) -> None:
        """Close the connection."""

    @abstractmethod
    async def read_state(self) -> RadioState:
        """Poll current frequency/mode/etc. (used to auto-fill the entry window)."""

    @abstractmethod
    async def set_frequency(self, freq_hz: int) -> None:
        """QSY the active VFO (e.g. click-to-tune from the band map)."""

    @abstractmethod
    async def set_mode(self, mode: Mode) -> None:
        """Set the operating mode."""

    async def set_ptt(self, on: bool) -> None:
        """Key/unkey the transmitter. Override if ``Capability.PTT`` is advertised."""
        raise RadioUnsupported(f"{self.backend_name} does not support PTT")

    async def send_cw(self, text: str, wpm: int | None = None) -> None:
        """Send CW via the rig's keyer. Override if ``Capability.SEND_CW``."""
        raise RadioUnsupported(f"{self.backend_name} does not support CW keying")

    async def read_wpm(self) -> int | None:
        """Current keyer speed in WPM, or ``None`` if the backend can't report it.

        Override if ``Capability.KEYER_SPEED``. Used by the logger's CW-speed
        modes that need to know (or restore) the rig's own speed; a ``None`` here
        makes those modes degrade gracefully to "set-only".
        """
        return None

    async def set_wpm(self, wpm: int) -> None:
        """Set the keyer speed (WPM) without keying any text. Override if
        ``Capability.KEYER_SPEED``."""
        raise RadioUnsupported(f"{self.backend_name} does not support setting keyer speed")

    async def stop_tx(self) -> None:
        """Immediately stop transmitting — abort CW and drop PTT (emergency stop).

        Default does nothing; backends that can transmit override it. Callers treat
        it as best-effort and never let it raise.
        """
        return None

    # ------------------------------------------------------------------ #
    # RIT (receiver incremental tuning)
    # ------------------------------------------------------------------ #
    async def set_rit(self, offset_hz: int) -> None:
        """Turn RIT on and set the receive offset to ``offset_hz`` (may be negative).

        Override if ``Capability.RIT_XIT``. Callers normally use :meth:`adjust_rit`
        / :meth:`clear_rit`, which keep the cached offset in step.
        """
        raise RadioUnsupported(f"{self.backend_name} does not support RIT")

    @property
    def rit_hz(self) -> int:
        """The RIT offset as last commanded or reported by the rig."""
        return self._rit_hz

    async def adjust_rit(self, delta_hz: int) -> int:
        """Move the RIT offset by ``delta_hz`` (clamped to ±``RIT_MAX_HZ``); return it."""
        target = max(-RIT_MAX_HZ, min(RIT_MAX_HZ, self._rit_hz + delta_hz))
        await self._apply_rit(target)
        return target

    async def clear_rit(self) -> None:
        """Reset the RIT offset to zero."""
        await self._apply_rit(0)

    async def _apply_rit(self, offset_hz: int) -> None:
        self._rit_hz = offset_hz  # before awaiting, so the next key press steps from here
        self._rit_inflight += 1
        try:
            await self.set_rit(offset_hz)
        finally:
            self._rit_inflight -= 1

    def _sync_rit(self, offset_hz: int | None) -> None:
        """Adopt the rig's reported RIT offset unless one of our own sets is pending
        (a status echo of an older step must not undo a newer one)."""
        if offset_hz is not None and not self._rit_inflight:
            self._rit_hz = offset_hz
