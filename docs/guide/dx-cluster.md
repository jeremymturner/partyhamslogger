# DX Cluster & Bandmap

![DX Cluster & Bandmap window](../screenshots/dx-cluster.png)

Open from **View → DX Cluster & Bandmap…**. Spots from a telnet cluster fill a
bandmap in its own window, so the logging window stays uncluttered. If the window
was open when you quit, it opens again next time.

## Choosing a cluster

![Clusters tab](../screenshots/dx-cluster-nodes.png)

The **Clusters** tab lists over 200 nodes, starting with a hand-picked set that suits
contesting. Type in the search box to narrow it by name, place or software (`england`,
`cc cluster`), pick a region, and click a column heading to sort.

- **★** — click to keep a cluster at the top.
- **Uptime** — how much of this month the node has been up. Under 95% shows in amber.
  Hover for the days since it was last down.
- **Users** — how many people are connected. It's blank for AR-Cluster nodes, whose
  counts seem to include their whole network.
- **Reply** — click **Check** to see which of the listed nodes are answering and how
  quickly. It tests the first 40, and doesn't log in.
- **Spots/min** — how busy the node was when you last used it, before your filters. It
  appears after a minute's connection, so it fills in as you try nodes.

Uptime and users come from [hamcluster.net](http://www.hamcluster.net/) by IW1QLH.
PartyHams downloads its list when you open this tab, at most once a day, and keeps it for
when you're offline.

**Double-click** a cluster to connect to it, or to switch from another. To use one that
isn't listed, type its `host:port` and click **Add**.

- **Log in as** — blank uses the log's station callsign. Most clusters allow one
  login per call, so a second computer needs a different one.
- **Ask for skimmer spots** — many nodes send only spots made by people until you ask.
  Tick this for a full CW or RTTY bandmap. It's greyed out where the node's command isn't
  known. Some nodes remember it for your call, so it can affect other programs that log
  in to the same node.
- **Connect when this window opens** — skips the **Connect** click.

If the link drops, PartyHams reconnects by itself, waiting a little longer after
each failed try. If the node drops the same login three times in quick succession it
stops trying, because another station is probably logged in with that call.
**Closing the window disconnects from the cluster.**

The two **RBN** (Reverse Beacon Network) entries carry every skimmer spot worldwide and ignore
commands.

## POTA spots

Tick **Show POTA spots from pota.app** on the Clusters tab to add the activators on
POTA's own spot list, refreshed every minute. It works alongside a cluster or with none
connected, and is on from the start in a POTA log. The choice is remembered separately
for POTA logs and all others.

These stations show their park number on the bandmap; hover for its name and location.
In a POTA log:

- A park you haven't worked shows as **new park** in green.
- Taking a call with **Space** or a double-click also fills in the park number, and the
  state for a US or Canadian park that lies in just one. Check them against what the
  station sends. Anything you've already typed is left alone.

On the Filters tab, **Only POTA activators** hides everyone else, and **Parks in** limits
them to places such as `OH MI`, `US` or `CA-ON`.

## Console

The **Console** tab shows the raw cluster text and takes typed commands. Commands under
**Send after every login** wait until the node has finished logging you in. If it asks
for a password or your name first, answer there and they follow.

## Filters

![Filters tab](../screenshots/dx-cluster-filters.png)

The **Filters** tab decides which spots you see on the bandmap, in the Spots list, as call
hints and with the next-spot keys. PartyHams does the filtering itself, so it works the
same on every cluster. Hidden spots aren't lost: loosen a filter and they come back.

| Filter | Use it to |
| --- | --- |
| **Spots from** | Show spots from people, skimmers, or both |
| **Skimmers needed** | Hide stations that only one or two skimmers heard, which are often miscopied calls. Stations a person spotted always show |
| **Spotted in** | Keep spots from your part of the world, so you see what you can probably hear |
| **Located in** | Show only stations on the continents you want |
| **Hide my own country** | Clear out domestic stations in a DX contest |
| **Parks in** / **Only POTA activators** | Hunt parks, in the places you want |
| **Only new multipliers** | Hunt multipliers |
| **Hide beacons** | Leave out beacons |
| **Blocked** | Never show a call, or any spot from a spotter. Right-clicking a spot on the bandmap adds to this |

Continents with nothing ticked mean anywhere. The bandmap's heading shows how many spots
are getting through (`34 of 80`), and its **Filters** box turns them all off and on.

**Keep spots for** sets how long a station stays after its last spot, and **Call hint
within** how close you must tune to see its call.

## Bandmap

The map shows the radio's current band, lowest frequency at the top, and follows the
dial (amber line; the shaded band is the hint range).

| Color | Meaning |
| --- | --- |
| Green, bold | New multiplier |
| Accent color | Workable, not a new multiplier |
| Dim, struck through | Already worked |

- **Click** a call to tune to it. Its call appears as a hint above the call field.
- **Double-click** to put the call in the call field too.
- **Click the frequency scale** to tune there. This stops any CQ in progress.
- **Wheel** to scroll, **Ctrl+wheel** or **− / +** to zoom.
- **Right-click** a call to remove it until it's next spotted, or to block it. Hover for the spotter, age and comment.
- The mode list shows only spots in the radio's mode unless you choose otherwise.

The **Spots** tab lists spots from every contest band as they arrive; double-click one to
tune to it and enter the call.

## Call hint

When you tune to a spotted station, its call appears above the call field, along
with whether it's worked or a new multiplier. Press **Space** in the empty call field
to take it. As in N1MM, a call you took this way is erased when you tune away.
FT8/FT4 spots never give a hint, because those stations share one dial frequency.

## Jumping between spots

| Key | Action |
| --- | --- |
| `Ctrl+↓` / `Ctrl+↑` | Next unworked spot, higher / lower in frequency |
| `Ctrl+Alt+↓` / `Ctrl+Alt+↑` | Next new multiplier, higher / lower in frequency |

On macOS, `Ctrl` is `⌘`. These are N1MM's keys: down the bandmap is up in frequency.
Going to a spot clears the entry fields, switches to **S&P**, and stops any CQ in
progress. If the radio can't get there, your entry is put back.

`Esc` (stop transmitting) and `F1`–`F12` also work while this window is in front.

## Limitations

- A spot that doesn't name its mode is placed by the band plan and the contest's modes,
  so an unusual one can land in the wrong mode.
- Multipliers that come from the exchange (sections, states) are recognized only for
  calls in your imported call history.
- Without a CAT radio, clicking a spot sets the band and mode and shows the call, and
  you tune by hand.
