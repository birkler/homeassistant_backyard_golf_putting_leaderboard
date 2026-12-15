# Backyard Golf — putting competition for Home Assistant

A Home Assistant add-on for a backyard putting green with four holes. It runs
on the Raspberry Pi 5 next to Home Assistant and serves a web page that guests
open on their phones to join the game.

- **Join from a phone.** Guests scan a QR code, type their name and they're in.
- **Courses from four holes.** The starting hole and the order define the
  course: clockwise or counter-clockwise from any hole, criss-cross, or your
  own order (for example `3,1,4,2`). Play one or more laps.
- **Turns are announced.** "Anna, you're up on hole 3." through any Home
  Assistant text-to-speech engine and speaker.
- **The hole lights up.** Pick one light or switch per hole from a dropdown.
  The hole being played turns on and the others turn off. All lights flash
  when the game ends.
- **Live leaderboard** on every phone, a scorecard, a TV mode for a big screen
  and all-time stats (wins, average putts, best round, aces).
- **Sensors and an image in Home Assistant** for dashboards and automations.

## Install

You need Home Assistant OS (or a Supervised install) on the Pi, which is what
provides add-ons.

### Option A: from GitHub (once this repo is pushed)

1. In Home Assistant go to **Settings → Add-ons → Add-on store** (called
   *Apps* in newer releases).
2. Open the **⋮** menu → **Repositories**, add
   `https://github.com/birkler/homeassistant_backyard_golf_putting_leaderboard`
   and close the dialog.
3. Find **Backyard Golf** in the store, click **Install**. The Pi builds the
   image the first time, which takes a few minutes.

### Option B: as a local add-on (no GitHub needed)

1. Install the **Samba share** or **Advanced SSH & Web Terminal** add-on so you
   can reach the Pi's `/addons` folder.
2. Copy the `backyard_golf` folder from this repo into `/addons/`, so you get
   `/addons/backyard_golf/config.yaml`.
3. In the add-on store open **⋮ → Check for updates**. **Backyard Golf**
   appears under *Local add-ons*. Click **Install**.

### Start it

1. On the add-on's **Configuration** tab, optionally set a **Host PIN**. Guests
   on the phone page then need the PIN to open the Host tab. The Home
   Assistant sidebar panel never asks for it.
2. **Start** the add-on and turn on **Show in sidebar**.
3. Open **Backyard Golf** from the sidebar → **Host** tab and set up:
   - **Holes and lights:** a name, the par and the light or switch for each of
     the four holes. Use **Test** to check that the right lamp turns on.
   - **Announcements:** the speaker (media player) and the text-to-speech
     engine, e.g. `tts.google_translate_en_com` or Home Assistant Cloud. Use
     **Test speaker**.
   - **Courses:** edit, add or remove courses.
4. **Save settings.**

Guests open `http://<pi-address>:8099/` on the same Wi-Fi. The QR code on the
Play and Leaderboard tabs links there. If the detected address is wrong, set
**Guest link** in Host → General.

## Playing

1. Guests join on the **Play** tab. The host can also add players who have no
   phone.
2. In **Host**, pick the course, the number of laps and the turn order (same
   order every hole, rotate who starts, or best score on the last hole goes
   first), then **Start game**.
3. The current hole's light turns on and the player is announced. Their phone
   shows "It's your turn!" with big buttons for the number of putts. Anyone
   else can tap **Enter score for …** to enter it for them.
4. After everyone has putted, the game moves on to the next hole of the
   course. **Undo**, **Skip for now** and **Repeat announcement** are there for
   when things go sideways.
5. At the end the winner is announced, the lights flash and the result is
   added to the all-time **Stats**.

Open `http://<pi-address>:8099/#tv` on a TV or tablet for a big-screen view
with the QR code, the current player and the scorecard.

## Home Assistant entities

The add-on writes these entities and refreshes them every minute (they
reappear within a minute after Home Assistant restarts):

| Entity | State | Useful attributes |
| --- | --- | --- |
| `sensor.backyard_golf_status` | `lobby`, `playing`, `finished` | `players`, `join_url` |
| `sensor.backyard_golf_current_player` | player name or `none` | `next_player` |
| `sensor.backyard_golf_current_hole` | hole number (0 when idle) | `hole_name`, `par`, `step`, `steps` |
| `sensor.backyard_golf_course` | course name | `holes`, `laps`, `sequence` |
| `sensor.backyard_golf_leader` | leader's name | `leaderboard` (full table) |
| `sensor.backyard_golf_leaderboard` | last update time | `entity_picture` (the image) |

### Leaderboard image

The leaderboard is rendered as a PNG every time a score changes:

- at `/local/backyard_golf/leaderboard.png` in Home Assistant (the add-on
  writes it to `/config/www/backyard_golf/`). If your `www` folder did not
  exist before, restart Home Assistant once so `/local` is served.
- at `http://<pi-address>:8099/leaderboard.png` straight from the add-on.

Show it on a dashboard with a picture-entity card:

```yaml
type: picture-entity
entity: sensor.backyard_golf_leaderboard
show_name: false
show_state: false
```

Or make it a camera entity: **Settings → Devices & services → Add integration
→ Generic Camera**, still image URL
`http://local-backyard-golf:8099/leaderboard.png` (local add-on) or
`http://<pi-address>:8099/leaderboard.png`.

### Example automation

```yaml
alias: Tell me who won backyard golf
triggers:
  - trigger: state
    entity_id: sensor.backyard_golf_status
    to: finished
actions:
  - action: notify.mobile_app_my_phone
    data:
      message: "{{ states('sensor.backyard_golf_leader') }} won backyard golf!"
```

## Development

The server is Python (aiohttp, Pillow, segno) with a plain-JS page; there is
no build step.

```sh
python3 -m venv .venv && .venv/bin/pip install -r backyard_golf/requirements.txt pytest
.venv/bin/pytest tests

# Run outside Home Assistant. HA_URL/HA_TOKEN are optional: without them the
# game works and Home Assistant calls are skipped.
cd backyard_golf
mkdir -p /tmp/bgdata
HA_URL=http://homeassistant.local:8123 HA_TOKEN=<long-lived token> \
DATA_DIR=/tmp/bgdata WWW_DIR=/tmp/bgwww PORT=8099 ../.venv/bin/python -m app
```

Then open http://localhost:8099/.

Layout:

```
repository.yaml            add-on repository metadata
backyard_golf/
  config.yaml              add-on manifest (ports, ingress, permissions)
  Dockerfile, run.sh       container image
  app/game.py              game rules: players, courses, turns, scoring
  app/storage.py           settings, saved game, all-time stats (/data)
  app/ha.py                Home Assistant REST client
  app/render.py            leaderboard PNG
  app/main.py              web server, WebSocket, sensors, lights, TTS
  app/static/              the phone web app
tests/                     pytest tests for the game rules and stats
```
