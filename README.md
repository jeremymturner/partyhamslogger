# PartyHams Logger

A cross-platform, multi-station amateur radio **contest logger** — N1MM-class
capability, dramatically easier to set up, configure, and operate.

![ARRL Field Day in PartyHams Logger — keyboard-first entry, a populated log, and a live multi-station network roster with chat](docs/screenshots/hero.png)

*ARRL Field Day — keyboard-first logging with a live multi-station roster and chat.*

![A Parks on the Air activation in PartyHams Logger — the park name and location on the station line, with park-to-park contacts in the log](docs/screenshots/hero-pota.png)

*Parks on the Air — the park name + location ride the station line, with park-to-park (P2P) contacts logged inline.*

Built with **Python 3.12 + Qt6 (PySide6)**. Runs on macOS, Windows, and Linux.

> 🚧 **Pre-alpha.** Scaffolding stage. See [IDEAS.md](IDEAS.md) for the full design
> document and decision log.

## What it is

- **Contest-first**, keyboard-driven logging in the spirit of N1MM Logger+.
- **Multi-station, peer-to-peer** over the LAN — several operators share one live
  log with cross-station dupe checking. No server, no single point of failure.
- **Radio CAT control** via **Hamlib** (universal) plus native **FlexRadio** and
  **Icom CI-V** drivers.
- **Pluggable** — new contests are data-driven definitions; new radios are
  backends. The MVP contest is **ARRL Field Day**.

See [IDEAS.md](IDEAS.md) §0 for the full list of locked design decisions.

## Project layout

```
src/partyhams/
├── core/      # QSO/operator models, dupe + identity logic
├── db/        # SQLite store (one log per station)
├── contest/   # pluggable contest engine + ARRL Field Day module
├── radio/     # radio abstraction + Hamlib / Flex / Icom CI-V backends
├── net/       # peer-to-peer UDP multicast sync (protocol + engine)
├── export/    # ADIF + Cabrillo writers
├── app/       # LogSession controller (Qt-free; the UI binds to this)
└── ui/        # PySide6 entry / log / score windows + first-run dialog
tests/         # contest, sync convergence, session, and export tests
```

Launch the logger with `make run`. On first launch it shows the **log-creation**
screen — pick the activity (Field Day; others as they're added), enter your call /
exchange / power and an optional network name. It then asks you to **select a
radio** (Hamlib, FlexRadio, or None for manual band/mode). Both the current log
and the radio choice are remembered (under `~/.partyhams/`), so the next launch
reopens your log straight into the keyboard-first entry window: type the call,
Enter walks the exchange fields, Enter logs. Live score and dupe checking update
as you go; **Export ADIF / Cabrillo** when you're done. The log is also
auto-saved to a timestamped ADIF backup on a timer (in an `adif-backups/`
folder next to the log file) so a crash never costs you more than a few QSOs;
configure it under **Logs → Auto-export…** (enable/disable, a 5–60 minute
interval, and an option to skip exports when no new QSOs have been logged).
Pick a look under **View → Theme** — three dark and three light schemes, defaulting
to match your OS appearance.

There's lots more: networked multi-station log + chat sync, a DX-cluster
bandmap with click-to-tune and call hints, WSJT-X digital-mode integration, QRZ lookups, POTA, a
contest calendar, an Auto-CQ, super-check-partial, and a per-station stats
drill-down, and a separate live **Statistics** window with dashboards and maps you
build yourself. The fastest tour is the built-in **Help → User Guide** (a screenshot
per screen) — also browsable on disk under [docs/guide/](docs/guide/index.md).

## Getting started (dev)

Requires Python 3.12+. Using [uv](https://docs.astral.sh/uv/):

```bash
uv venv
uv pip install -e ".[dev]"

# run the tests
uv run pytest

# launch the app (UI is minimal at this stage)
uv run partyhams
```

Or with stock tooling:

```bash
python3.12 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
pytest
python -m partyhams
```

### Packaging a standalone build

Build a self-contained app for the current platform with `make package`
(Windows `.exe`, macOS `.app`, or Linux binary). AppImage / `.deb` / `.rpm`
and macOS universal2 builds have their own `make package-*` targets. See
[docs/PACKAGING.md](docs/PACKAGING.md) for prerequisites and per-platform notes
— PyInstaller can't cross-compile, so each artifact builds on its own OS.

To publish a tagged GitHub release (build + checksums + upload via `gh`), run
`make release VERSION=v0.1.0` — see [docs/RELEASING.md](docs/RELEASING.md).

### Try the peer-to-peer sync (Phase-0 spike)

See the multi-station log sync in action — run in two terminals (or on two
machines on the same LAN), each with a different callsign:

```bash
make spike CALL=W7ABC
make spike CALL=K2XYZ
```

Each instance logs a fake QSO every few seconds; watch the **QSO count** climb
together and the **log hash** match — that's the peer-to-peer log converging.

### WSJT-X (FT8/FT4) integration

PartyHams can listen to WSJT-X over UDP: QSOs you log in WSJT-X land in your
PartyHams log automatically, and in a data mode the F-key bar is replaced by a
live WSJT-X panel (decodes, transmit state, Tx period). See
[docs/WSJTX.md](docs/WSJTX.md) for the WSJT-X + rig setup.

## License

[GPL-3.0-or-later](LICENSE). Free and open source, in keeping with the amateur
radio software tradition (Hamlib, fldigi, WSJT-X).

## 73
Contributions welcome once the foundation settles. de PartyHams.
