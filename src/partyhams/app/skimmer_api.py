"""Worked-before lookup API for CW skimmers (IQ Skimmer and friends).

A tiny line-oriented TCP service a skimmer connects to so it can ask, for each
callsign it decodes, "has this station already been worked on this band and
mode?" — and colour the call accordingly. Plain text on purpose, like the sync
protocol: you can drive it by hand with ``nc localhost 52001``.

Protocol (one request per line, one reply line per request, ASCII, case-insensitive
commands; a connection stays open for any number of requests)::

    CHECK <call> <freq-or-band> [mode]   ->  NEW <call> <band> <mode>
                                          |  WORKED <call> <band> <mode>
                                          |  ERR <reason>
    REV                                  ->  REV <token>
    HELLO                                ->  PARTYHAMS 1 <contest-id> <station-call>
    PING                                 ->  PONG

``<freq-or-band>`` is a frequency in Hz (``14025300``), kHz (``14025.3``) or MHz
(``14.0253``), or a band label (``20m``). ``[mode]`` defaults to ``CW``; matching
is by mode *group* (CW / Phone / Digital) so ``USB`` and ``LSB`` are the same slot.
``REV`` returns a token that changes whenever the log changes, so a client can
cache answers and drop its cache only when the token moves.

The answer always reflects the log that is open *now* (the network-wide merged
log): the server is given a ``session_provider`` callable rather than a session,
so it keeps working across New / Open Log switches. Qt-free; it runs on the
app's asyncio loop, so it reads the session on the same thread the UI does.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from typing import TYPE_CHECKING

from partyhams.core.models import Band, Mode, band_by_label, band_for_freq, mode_group_for

if TYPE_CHECKING:
    from partyhams.app.session import LogSession

log = logging.getLogger(__name__)

#: Default TCP port the API listens on.
DEFAULT_PORT = 52001
#: Protocol version reported by ``HELLO``.
PROTOCOL_VERSION = 1
#: Longest request line accepted; anything longer is a confused client.
MAX_LINE = 256


def parse_band(token: str) -> Band | None:
    """A band from a frequency (Hz, kHz or MHz) or a band label like ``20m``."""
    text = token.strip().lower()
    if not text:
        return None
    if text.endswith("m") and not text.endswith("hz"):
        return band_by_label(text)
    try:
        value = float(text)
    except ValueError:
        return None
    if value <= 0:
        return None
    # Pick the unit by magnitude: no amateur band sits where these ranges overlap.
    if value >= 1_000_000:
        hz = value
    elif value >= 1_000:
        hz = value * 1_000
    else:
        hz = value * 1_000_000
    return band_for_freq(round(hz))


def parse_mode(token: str | None) -> Mode | None:
    """A :class:`Mode` from its name (``CW``, ``USB``, ``FT8`` …); ``SSB`` means USB."""
    if not token:
        return Mode.CW
    name = token.strip().upper()
    if name in ("SSB", "PH", "PHONE"):
        name = "USB"
    try:
        return Mode(name)
    except ValueError:
        return None


def worked_on(session: LogSession, call: str, band: Band, mode: Mode) -> bool:
    """True if ``call`` is already in the log on ``band`` in ``mode``'s group."""
    call = call.upper()
    group = mode_group_for(mode)
    return any(
        q.call.upper() == call and q.band == band and q.mode_group == group
        for q in session.qsos()  # already excludes deleted QSOs
    )


def log_revision(session: LogSession | None) -> str:
    """A token that changes whenever the open log changes (a QSO added, edited,
    deleted, or a different log opened)."""
    if session is None:
        return "0"
    return f"{id(session):x}.{len(session.qsos())}.{session.engine.clock.value}"


def handle_line(line: str, session: LogSession | None) -> str:
    """The reply to one request line (without the trailing newline)."""
    parts = line.split()
    if not parts:
        return "ERR empty request"
    command = parts[0].upper()
    if command == "PING":
        return "PONG"
    if command == "REV":
        return f"REV {log_revision(session)}"
    if command == "HELLO":
        if session is None:
            return f"PARTYHAMS {PROTOCOL_VERSION} - -"
        call = session.config.my_call or "-"
        return f"PARTYHAMS {PROTOCOL_VERSION} {session.contest.id} {call}"
    if command == "CHECK":
        if len(parts) not in (3, 4):
            return "ERR usage: CHECK <call> <freq-or-band> [mode]"
        if session is None:
            return "ERR no log open"
        call = parts[1].upper()
        band = parse_band(parts[2])
        if band is None:
            return f"ERR unknown band or frequency {parts[2]}"
        mode = parse_mode(parts[3] if len(parts) == 4 else None)
        if mode is None:
            return f"ERR unknown mode {parts[3]}"
        verdict = "WORKED" if worked_on(session, call, band, mode) else "NEW"
        return f"{verdict} {call} {band.label} {mode.value}"
    return f"ERR unknown command {command}"


class SkimmerApiServer:
    """Serves :func:`handle_line` over TCP to any number of skimmer clients."""

    def __init__(self, session_provider: Callable[[], LogSession | None]) -> None:
        self._session = session_provider
        self._server: asyncio.base_events.Server | None = None
        self._clients: set[asyncio.StreamWriter] = set()
        self.host = ""
        self.port = 0
        #: Why the last start failed (e.g. port in use), or "" if it didn't.
        self.last_error = ""

    @property
    def running(self) -> bool:
        return self._server is not None

    @property
    def client_count(self) -> int:
        return len(self._clients)

    async def start(self, host: str, port: int) -> bool:
        """(Re)start listening on ``host:port``. Returns False (and sets
        :attr:`last_error`) if the port can't be bound."""
        await self.stop()
        self.host, self.port = host, port
        try:
            self._server = await asyncio.start_server(self._serve, host, port)
        except OSError as exc:
            self.last_error = f"Skimmer API can't listen on {host}:{port} ({exc.strerror or exc})"
            log.warning(self.last_error)
            return False
        self.last_error = ""
        if port == 0:  # ephemeral (tests): report the port actually bound
            self.port = self._server.sockets[0].getsockname()[1]
        log.info("Skimmer API listening on %s:%s", host, self.port)
        return True

    async def stop(self) -> None:
        self.last_error = ""
        if self._server is None:
            return
        self._server.close()
        for writer in list(self._clients):
            writer.close()
        try:
            await self._server.wait_closed()
        except Exception:  # noqa: BLE001 - shutting down; nothing useful to do
            pass
        self._server = None
        self._clients.clear()

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self._clients.add(writer)
        try:
            while True:
                raw = await reader.readline()
                if not raw:
                    break  # client closed
                if len(raw) > MAX_LINE:
                    writer.write(b"ERR line too long\n")
                    break
                line = raw.decode("ascii", errors="replace").strip()
                if not line:
                    continue
                try:
                    reply = handle_line(line, self._session())
                except Exception as exc:  # noqa: BLE001 - never let one request kill the server
                    log.exception("Skimmer API request failed: %r", line)
                    reply = f"ERR internal error ({type(exc).__name__})"
                writer.write(reply.encode("ascii", errors="replace") + b"\n")
                await writer.drain()
        except (ConnectionError, asyncio.IncompleteReadError, ValueError):
            # ValueError: a line past the stream's buffer limit.
            pass
        finally:
            self._clients.discard(writer)
            writer.close()
