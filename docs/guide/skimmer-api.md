# Skimmer API (IQ Skimmer)

**Logs → Skimmer API…** lets a CW skimmer such as IQ Skimmer ask, for every
callsign it decodes, whether that station has already been worked on this band
and mode. IQ Skimmer then shows calls you still need in **bright green** (worked
calls stay red) and lists them in its alerts area as *NOT WORKED*.

## Setup

1. In PartyHams Logger open **Logs → Skimmer API…**, tick **Answer worked-before
   lookups from skimmers**, and keep the default port **52001** unless something
   else uses it.
2. If IQ Skimmer runs on a **different computer**, also tick **Allow connections
   from other computers** (and allow the port through that computer's firewall).
3. In IQ Skimmer open **Preferences…** (Cmd+, / Ctrl+,), tick **Party Hams
   connection**, and enter the logger's address (`127.0.0.1` on the same
   computer) and port. Its status line shows the contest and station call once
   connected.

The dialog shows whether the API is listening and how many skimmers are
connected. The setting is remembered, and the API keeps serving whichever log is
open, across New / Open Log.

## How "worked" is decided

A call counts as worked when the open log — the whole network-synced log, not
just this station's QSOs — has a QSO with that exact call on the same band in the
same mode group (CW, Phone, or Digital). This is deliberately band + mode, even in
a contest whose dupe rule is stricter or looser. As soon as a QSO is logged,
edited, or deleted the skimmer is told the log changed and re-checks its calls,
so a just-worked call turns red within about a second.

## Protocol

Plain text over TCP, one request per line and one reply per request — you can
try it with `nc 127.0.0.1 52001`:

| Request | Reply |
| --- | --- |
| `CHECK <call> <freq-or-band> [mode]` | `NEW <call> <band> <mode>`, `WORKED <call> <band> <mode>`, or `ERR <reason>` |
| `REV` | `REV <token>` — changes whenever the log changes |
| `HELLO` | `PARTYHAMS 1 <contest-id> <station-call>` |
| `PING` | `PONG` |

`<freq-or-band>` is a frequency in Hz (`14025300`), kHz (`14025.3`) or MHz
(`14.0253`), or a band such as `20m`. `mode` defaults to `CW`.

## Limitations

- Read-only: skimmers can look calls up but can't log or change anything.
- No authentication — leave **Allow connections from other computers** off
  unless you need it, and use it only on a network you trust.
