# New Log

![New Log dialog](../screenshots/new-log.png)

Create a new contest log from **Logs → New Log…** (also shown at first launch
when no log is remembered).

## What you set

- **Activity** — **General Logging** (an everyday logbook), **POTA** (a park
  activation), or **Contesting**.
- **Contest** (Contesting only) — pick from ARRL Field Day plus ~90 contests in
  the contest catalog (CQ WW, WPX, ARRL DX, Sweepstakes, NAQP, CWT, QSO parties,
  European and VHF contests…). Type to filter the list. Below it you'll see the
  exchange, how points and multipliers work, a link to the official rules, and,
  for some contests, a note that the score is **approximate** (a rule such as a
  power multiplier or bonus station isn't modelled). The contest decides the entry
  fields, dupe rule, scoring, and multipliers.
- **Station callsign** — your station call (`my_call`), used in the title bar,
  exports, and as the network identity.
- **Operator** — the operator initials/call for this seat (multi-op logs record
  who made each QSO).
- **Sent exchange** — what you send (e.g. Field Day class and section).
- **Network** — a multicast group name to join other stations, or blank for a
  standalone/offline log. See the [Network panel](network-panel.md).
- **Contest-specific fields** — extra options the contest defines (power, etc.).

Accepting creates a new SQLite log file under your logs directory and opens it.

## Limitations

- The contest list comes from the built-in definitions and the contest catalog
  (ported from the open-source not1mm logger); other contests aren't selectable
  yet. See `docs/CONTEST_CATALOG.md` to add one.
- Serial-number contests number each station's QSOs separately (1, 2, 3, …); the
  next number shows in the station bar and is available to macros as `{SN}`
  (`{EXCH}` includes it).
- Approximate contests: the log and Cabrillo are correct, but check the claimed
  score against the sponsor's rules.
- Network logs require all stations to use the **same** group name on the same
  LAN.
- Station/exchange details are baked into the log at creation; to change them
  significantly, start a new log.
