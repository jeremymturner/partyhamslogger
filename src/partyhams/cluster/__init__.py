"""Telnet DX-cluster client: connect, parse spots, tune the radio.

Parsing is kept pure and unit-testable (:func:`parse_spot`); the transport
(:class:`ClusterClient`) is a thin async wrapper over :func:`asyncio.open_connection`
that logs in, reads lines, parses spots, and fires an ``on_spot`` callback.

A spot line from a DX cluster looks like::

    DX de W3LPL:     14025.0  DX0CALL      CW 599 NICE SIGNAL          1234Z

The numeric field is the spotted frequency in kHz; we convert it to Hz so the
rest of the app (which works in Hz) can tune to it directly.
"""

from __future__ import annotations

import asyncio
import re
import time
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass

from partyhams.core.models import band_for_freq

# "DX de <spotter>: <freq-kHz> <dx-call> <comment...> <time>Z [grid]". Skimmer
# spotters end in "-#"; a long spotter can run its colon right up to the frequency;
# the comment is free-form and optional; some nodes append a grid after the time.
_SPOT_RE = re.compile(
    r"""^DX\s+de\s+
        (?P<spotter>[A-Za-z0-9/\-\#]+?)(?::\s*|\s+)
        (?P<freq>\d+(?:\.\d+)?)\s+
        (?P<dx>[A-Za-z0-9/]+)
        (?:\s+(?P<comment>.*?))?
        \s*(?P<time>\d{3,4})(?:Z(?:\s+[A-Za-z0-9]{2,6})?)?\s*$
    """,
    re.VERBOSE,
)
# Some nodes drop the "-#", but the report still reads like "24 dB  22 WPM  CQ".
_SKIMMER_COMMENT_RE = re.compile(r"\b\d+\s*dB\s+\d+\s*(WPM|BPS)\b", re.IGNORECASE)
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


@dataclass(frozen=True)
class Spot:
    """A single DX-cluster spot, with the frequency normalised to Hz."""

    spotter: str
    freq_hz: int
    dx_call: str
    comment: str
    time: str  # the cluster's "HHMMZ" timestamp, as sent
    band: str  # band label (e.g. "20m"), or "?" if out of band

    @property
    def is_skimmer(self) -> bool:
        """Spotted by a CW Skimmer / Reverse Beacon node rather than a person."""
        return self.spotter.endswith("#") or bool(_SKIMMER_COMMENT_RE.search(self.comment))


def parse_spot(line: str) -> Spot | None:
    """Parse one DX-cluster line into a :class:`Spot`, or ``None`` if it isn't one.

    Handles varying whitespace and an optional colon after the spotter. The
    frequency is given in kHz on the wire and converted to Hz. Non-spot lines
    (login prompts, chatter, WWV/WCY bulletins) return ``None``.
    """
    text = _CONTROL_RE.sub("", line).strip()  # some nodes ring the bell on a spot
    if not text.upper().startswith("DX DE"):
        return None
    match = _SPOT_RE.match(text)
    if match is None:
        return None
    try:
        freq_khz = float(match.group("freq"))
    except ValueError:
        return None
    freq_hz = int(round(freq_khz * 1000))
    if freq_hz <= 0:
        return None
    band = band_for_freq(freq_hz)
    comment = (match.group("comment") or "").strip()
    return Spot(
        spotter=match.group("spotter").upper(),
        freq_hz=freq_hz,
        dx_call=match.group("dx").upper(),
        comment=comment,
        time=f"{match.group('time')}Z",
        band=band.label if band is not None else "?",
    )


# A login prompt asks for a call and ends in ":" or ">" ("login: ", "Please enter
# your call:"). Most arrive *without* a line ending, so the client also checks the
# unterminated tail of what it has read.
_LOGIN_RE = re.compile(r"(login|call(sign)?)\b.*[:>]\s*$", re.IGNORECASE)

# A node asking a person something at login. Commands sent now would be taken as the
# answer, so they wait until it has been answered.
_QUESTION_RE = re.compile(
    r"password[^>]*$|\b(name|qth)\b[^>]*[:?]\s*$|enter your (name|qth)[^>]*$", re.IGNORECASE
)

OnSpot = Callable[[Spot], None] | Callable[[Spot], Awaitable[None]]

#: If a node never shows a prompt we recognise, send the call after this much silence.
LOGIN_FALLBACK_S = 5.0
#: Send the user's commands once the node has been quiet this long after login...
COMMAND_QUIET_S = 1.5
#: ...or, on a feed that never pauses, this long after login.
COMMAND_MAX_WAIT_S = 8.0
#: Give up when the node drops this many logins in a row, each within DROP_S: another
#: station is probably using the same callsign, and reconnecting would only fight it.
MAX_LOGIN_DROPS = 3
DROP_S = 300.0
#: Send an empty line this often so idle links aren't dropped (N1MM's "keep alive").
KEEPALIVE_S = 240.0
#: Reconnect delays: start here, double up to the maximum.
RECONNECT_MIN_S = 5.0
RECONNECT_MAX_S = 120.0
#: A connection that lasted this long was healthy: start the delays over.
HEALTHY_S = 60.0
CONNECT_TIMEOUT_S = 15.0
_MAX_LINE = 8192

_IAC, _SB, _SE = 255, 250, 240


def strip_telnet(data: bytes) -> tuple[bytes, bytes]:
    """Remove telnet option negotiation; return ``(text, incomplete_tail)``.

    The tail is an IAC sequence cut off by the end of ``data``: prepend it to the
    next read.
    """
    out = bytearray()
    i = 0
    while i < len(data):
        if data[i] != _IAC:
            out.append(data[i])
            i += 1
            continue
        if i + 1 >= len(data):
            return bytes(out), data[i:]
        command = data[i + 1]
        if command == _IAC:  # an escaped 0xFF byte
            out.append(_IAC)
            i += 2
        elif command == _SB:
            end = data.find(bytes((_IAC, _SE)), i + 2)
            if end < 0:
                # Unfinished subnegotiation; don't hoard a bogus endless one.
                return bytes(out), data[i:] if len(data) - i < _MAX_LINE else b""
            i = end + 2
        elif command > _SB:  # WILL / WONT / DO / DONT + option
            if i + 2 >= len(data):
                return bytes(out), data[i:]
            i += 3
        else:
            i += 2
    return bytes(out), b""


class LoginDropped(Exception):
    """The node keeps closing our connection after login."""


class ClusterClient:
    """Async telnet DX-cluster client.

    Connects to ``host:port``, sends ``login_call`` when the cluster prompts for
    a login, then any ``commands``, then reads lines, parses spots, and invokes
    ``on_spot`` for each (and ``on_line`` for every line). :meth:`run` handles one
    connection and returns when the peer closes the stream or :meth:`disconnect` is
    called; :meth:`run_forever` keeps reconnecting until then, or raises
    :class:`LoginDropped` if the node keeps throwing us off.
    """

    def __init__(
        self,
        host: str,
        port: int,
        login_call: str,
        on_spot: OnSpot | None = None,
        on_status: Callable[[str], None] | None = None,
        on_line: Callable[[str], None] | None = None,
        commands: Callable[[], Sequence[str]] | Sequence[str] = (),
    ) -> None:
        self.host = host
        self.port = port
        self.login_call = login_call
        self.on_spot = on_spot
        self.on_status = on_status
        self.on_line = on_line
        self._commands = commands
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._logged_in = False
        self._stopped = False
        self._login_at = 0.0  # time.monotonic() of the login
        self._commands_due = False
        self._last_text = ""  # the last thing the node said, to spot a question

    @property
    def logged_in(self) -> bool:
        return self._logged_in and self._writer is not None

    @property
    def commands(self) -> list[str]:
        """What to send after a login. Asked for each time, so a reconnect uses the
        user's current choices."""
        commands = self._commands() if callable(self._commands) else self._commands
        return [c.strip() for c in commands if c.strip()]

    @property
    def commands_due(self) -> bool:
        """Logged in, but the commands haven't been sent yet."""
        return self._commands_due

    @property
    def login_at(self) -> float:
        """``time.monotonic()`` of the latest login."""
        return self._login_at

    async def connect(self) -> None:
        self._logged_in = self._commands_due = False
        self._reader, self._writer = await asyncio.wait_for(
            asyncio.open_connection(self.host, self.port), CONNECT_TIMEOUT_S
        )
        self._status(f"Connected to {self.host}:{self.port}")

    async def run_forever(self) -> None:
        """Stay connected: on any drop, wait (backing off) and connect again."""
        delay = RECONNECT_MIN_S
        drops = 0
        while not self._stopped:
            started = time.monotonic()
            reason = "connection closed"
            dropped = False
            try:
                await self.run()
                dropped = self._logged_in
            except (OSError, TimeoutError) as exc:
                reason = str(exc) or "timed out"
            finally:
                self._close()
            if self._stopped:
                break
            lasted = time.monotonic() - started
            drops = drops + 1 if dropped and lasted < DROP_S else 0
            if drops >= MAX_LOGIN_DROPS:
                raise LoginDropped(
                    f"{self.host} keeps dropping {self.login_call}. If another station is "
                    'using that call, set a different "Log in as" on the Clusters tab.'
                )
            if lasted >= HEALTHY_S:
                delay = RECONNECT_MIN_S
            self._status(f"{self.host}: {reason} — retrying in {delay:.0f} s")
            await asyncio.sleep(delay)
            delay = min(delay * 2, RECONNECT_MAX_S)

    async def run(self) -> None:
        """Read lines until the stream closes or :meth:`disconnect` is called."""
        if self._reader is None:
            await self.connect()
        reader = self._reader
        assert reader is not None
        raw_tail, text = b"", ""
        try:
            while not self._stopped:
                if self._commands_due:
                    timeout = COMMAND_QUIET_S
                else:
                    timeout = KEEPALIVE_S if self._logged_in else LOGIN_FALLBACK_S
                try:
                    data = await asyncio.wait_for(reader.read(4096), timeout)
                except TimeoutError:
                    if self._commands_due:
                        await self._send_commands()
                    elif self._logged_in:
                        await self.send("")
                    else:
                        await self._send_login()
                    continue
                if not data:
                    break  # peer closed the connection
                clean, raw_tail = strip_telnet(raw_tail + data)
                text += clean.decode(errors="replace")
                *lines, text = text.split("\n")
                for line in lines:
                    await self._handle_line(line.rstrip("\r"))
                if not self._logged_in and _LOGIN_RE.search(text):
                    prompt, text = text, ""
                    self._line(prompt)
                    await self._send_login()
                text = text[-_MAX_LINE:]
                if text.strip():
                    self._last_text = text
                waited = time.monotonic() - self._login_at
                if self._commands_due and waited > COMMAND_MAX_WAIT_S:
                    await self._send_commands()
            if text.strip():
                await self._handle_line(text.rstrip("\r"))
        except ConnectionError:
            pass
        finally:
            self._status("Disconnected")

    async def _handle_line(self, line: str) -> None:
        self._line(line)
        if line.strip():
            self._last_text = line
        if not self._logged_in and _LOGIN_RE.search(line):
            await self._send_login()
            return
        spot = parse_spot(line)
        if spot is None or self.on_spot is None:
            return
        result = self.on_spot(spot)
        if asyncio.iscoroutine(result):
            await result

    async def _send_login(self) -> None:
        if self._writer is None:
            return
        self._logged_in = True
        self._login_at = time.monotonic()
        self._commands_due = bool(self.commands)
        self._last_text = ""
        await self.send(self.login_call)
        self._status(f"Logged in to {self.host} as {self.login_call}")

    async def _send_commands(self) -> None:
        """Send the user's commands, unless the node is waiting for an answer."""
        if _QUESTION_RE.search(self._last_text):
            self._status(f"{self.host} is asking a question: answer it on the Console tab")
            return
        self._commands_due = False
        for command in self.commands:
            await self.send(command)

    async def send(self, text: str) -> None:
        """Send one command line to the cluster."""
        writer = self._writer
        if writer is None:
            return
        writer.write(f"{text}\r\n".encode())
        await writer.drain()

    async def disconnect(self) -> None:
        self._stopped = True
        self._close()

    def _close(self) -> None:
        if self._writer is not None:
            self._writer.close()
        self._reader = self._writer = None

    def _line(self, line: str) -> None:
        if self.on_line is not None:
            self.on_line(_CONTROL_RE.sub("", line))

    def _status(self, message: str) -> None:
        if self.on_status is not None:
            self.on_status(message)
