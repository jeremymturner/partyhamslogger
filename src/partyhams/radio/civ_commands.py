"""Shared CI-V command layer for Icom backends.

Both the serial (:class:`~partyhams.radio.icom_civ.IcomCIV`) and network
(:class:`~partyhams.radio.icom_net.IcomNet`) Icom backends speak the *same*
CI-V command set — they differ only in transport. This base captures the
command/response logic (read freq+mode, set freq/mode, PTT, CW, keyer speed) on top of an
abstract :meth:`_transact`, so the two transports can't drift apart.

A subclass must set ``civ_address`` and implement :meth:`_transact` (plus the
lifecycle ``connect``/``disconnect``).
"""

from __future__ import annotations

from partyhams.core.models import Mode
from partyhams.radio.base import Capability, Radio, RadioState, RadioUnsupported
from partyhams.radio.civ_protocol import (
    ACK_NG,
    ACK_OK,
    CIV_ADDR_IC7610,
    CMD_LEVEL,
    CMD_PTT,
    CMD_READ_FREQ,
    CMD_READ_MODE,
    CMD_RIT,
    CMD_SEND_CW,
    CMD_SET_FREQ,
    CMD_SET_MODE,
    KEY_SPEED_MAX_WPM,
    KEY_SPEED_MIN_WPM,
    SUB_KEYER_SPEED,
    SUB_RIT_FREQ,
    SUB_RIT_ON,
    bcd_to_freq,
    civ_to_mode,
    civ_to_rit,
    cw_chunks,
    freq_to_bcd,
    level_to_wpm,
    mode_to_civ,
    rit_to_civ,
    wpm_to_level,
)


class CivRadio(Radio):
    """CI-V command behaviour shared by the serial and network Icom backends."""

    #: The radio's CI-V address (IC-705 ``0xA4``, IC-7610 ``0x98``).
    civ_address: int = 0
    keyer_wpm_range = (KEY_SPEED_MIN_WPM, KEY_SPEED_MAX_WPM)

    # Bumped by stop_tx so a multi-piece send_cw stops between pieces.
    _cw_generation = 0
    # Consecutive polls with no keyer-speed reply; after a few, stop asking so a rig
    # that won't answer 14 0C doesn't add a timeout to every poll.
    _wpm_misses = 0
    _WPM_MISS_LIMIT = 3
    # Same idea for the RIT offset read (21 00).
    _rit_misses = 0

    @property
    def capabilities(self) -> Capability:
        caps = (
            Capability.FREQUENCY
            | Capability.MODE
            | Capability.VFO_AB
            | Capability.SPLIT
            | Capability.PTT
            | Capability.S_METER
            | Capability.RIT_XIT
            | Capability.SPECTRUM
            | Capability.SEND_CW
            | Capability.KEYER_SPEED
        )
        if self.civ_address == CIV_ADDR_IC7610:
            caps |= Capability.SUB_RECEIVER  # dual receive
        return caps

    # ------------------------------------------------------------------ #
    # Radio interface — built on _transact()
    # ------------------------------------------------------------------ #
    async def read_state(self) -> RadioState:
        freq_payload = await self._transact(bytes([CMD_READ_FREQ]), response_cmd=CMD_READ_FREQ)
        mode_payload = await self._transact(bytes([CMD_READ_MODE]), response_cmd=CMD_READ_MODE)
        if freq_payload is None and mode_payload is None:
            # Silence on both reads means the link is gone (LAN session dropped, cable
            # pulled, rig off). Raise so RadioPoller reconnects instead of showing 0 Hz.
            raise OSError("no response from radio")
        freq = bcd_to_freq(freq_payload[1:6]) if freq_payload and len(freq_payload) >= 6 else 0
        mode = civ_to_mode(mode_payload[1]) if mode_payload and len(mode_payload) >= 2 else Mode.USB
        wpm = await self._poll_wpm()
        await self._poll_rit()
        return RadioState(freq_hz=freq, mode=mode, wpm=wpm)

    async def _poll_wpm(self) -> int | None:
        if self._wpm_misses >= self._WPM_MISS_LIMIT:
            return None
        wpm = await self.read_wpm()
        self._wpm_misses = 0 if wpm is not None else self._wpm_misses + 1
        return wpm

    async def set_frequency(self, freq_hz: int) -> None:
        await self._transact(bytes([CMD_SET_FREQ]) + freq_to_bcd(freq_hz), ack=True)

    async def set_mode(self, mode: Mode) -> None:
        civ = mode_to_civ(mode)
        if civ is None:
            raise RadioUnsupported(f"Icom CI-V has no mapping for {mode}")
        await self._transact(bytes([CMD_SET_MODE, civ]), ack=True)

    async def set_ptt(self, on: bool) -> None:
        await self._transact(bytes([CMD_PTT, 0x00, 0x01 if on else 0x00]), ack=True)

    async def set_wpm(self, wpm: int) -> None:
        # Fire-and-forget — no ACK wait.  Holding the lock for 1.5 s while waiting
        # for an ACK would block the polling loop and delay freq/mode updates.
        await self._transact(
            bytes([CMD_LEVEL, SUB_KEYER_SPEED]) + wpm_to_level(wpm), expect=False
        )

    async def send_cw(self, text: str, wpm: int | None = None) -> None:
        # CI-V "send CW message" (0x17) + ASCII, keyed by the rig's own keyer. One
        # command holds at most 30 characters, so longer text goes as several; the
        # rig queues them. Set the speed first so the whole message goes at ``wpm``.
        generation = self._cw_generation
        if wpm is not None:
            # Wait for the speed's ACK before the text: the IC-7300 MK2 over TCP
            # ignores a CW frame that arrives back-to-back with another command.
            await self._transact(
                bytes([CMD_LEVEL, SUB_KEYER_SPEED]) + wpm_to_level(wpm), ack=True
            )
        for chunk in cw_chunks(text):
            if self._cw_generation != generation:
                return  # stop_tx (Esc) ran while we were sending — drop the rest
            reply = await self._transact(bytes([CMD_SEND_CW]) + chunk, ack=True)
            if reply is not None and reply[0] == ACK_NG:
                raise OSError(f"radio rejected CW text {chunk.decode()!r}")

    async def read_wpm(self) -> int | None:
        reply = await self._transact(
            bytes([CMD_LEVEL, SUB_KEYER_SPEED]), response_cmd=CMD_LEVEL
        )
        if reply is None or len(reply) < 4 or reply[1] != SUB_KEYER_SPEED:
            return None
        self._wpm_misses = 0
        return level_to_wpm(reply[2:4])

    async def read_rit(self) -> int | None:
        """The rig's RIT offset in Hz (``21 00``), or None if it doesn't answer."""
        reply = await self._transact(bytes([CMD_RIT, SUB_RIT_FREQ]), response_cmd=CMD_RIT)
        if reply is None or len(reply) < 5 or reply[1] != SUB_RIT_FREQ:
            return None
        return civ_to_rit(reply[2:5])

    async def _poll_rit(self) -> None:
        # Keep the cached offset in step with the rig's own RIT knob, so the next
        # arrow-key step starts from what the operator actually hears.
        if self._rit_misses >= self._WPM_MISS_LIMIT:
            return
        hz = await self.read_rit()
        self._rit_misses = 0 if hz is not None else self._rit_misses + 1
        self._sync_rit(hz)

    async def set_rit(self, offset_hz: int) -> None:
        # Fire-and-forget like set_wpm: arrow-key auto-repeat sends a burst, and
        # waiting on each ACK would stall the poll loop behind the lock.
        await self._transact(bytes([CMD_RIT, SUB_RIT_FREQ]) + rit_to_civ(offset_hz), expect=False)
        await self._transact(bytes([CMD_RIT, SUB_RIT_ON, 0x01]), expect=False)

    async def stop_tx(self) -> None:
        # 0x17 0xFF cancels CW; then drop PTT — best effort. Bump the generation first
        # so a send_cw still working through pieces doesn't send any more.
        self._cw_generation += 1
        try:
            await self._transact(bytes([CMD_SEND_CW, 0xFF]), expect=False)
        except OSError:
            pass
        try:
            await self._transact(bytes([CMD_PTT, 0x00, 0x00]), ack=True)
        except OSError:
            pass

    # ------------------------------------------------------------------ #
    # transport — implemented per backend
    # ------------------------------------------------------------------ #
    async def _transact(
        self,
        payload: bytes,
        response_cmd: int | None = None,
        ack: bool = False,
        expect: bool = True,
    ) -> bytes | None:
        """Send a CI-V command payload and return the matching response payload.

        ``response_cmd`` selects a reply by command byte; ``ack`` instead accepts a
        bare ACK (``0xFB``)/NG (``0xFA``); ``expect=False`` sends fire-and-forget.
        Returns ``None`` on timeout or when nothing is expected.
        """
        raise NotImplementedError


def is_ack(payload: bytes) -> bool:
    """True if ``payload`` is a CI-V ACK (OK) or NG response byte."""
    return bool(payload) and payload[0] in (ACK_OK, ACK_NG)
