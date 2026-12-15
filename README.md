# Backyard Golf — putting competition for Home Assistant

A Home Assistant add-on for a backyard putting green with four cups, each
marked by a flag: red, white, yellow and blue. It runs
on the Raspberry Pi 5 next to Home Assistant and serves a web page that guests
open on their phones to join the game.

- **Join from a phone.** Guests scan a QR code, type their name and they're in.
- **Holes and rounds.** A hole is played from one flag to another, e.g.
  White → Yellow (6.1 m). With four flags there are 12 holes (White → Red and
  Red → White are different holes with the same distance). A round is four
  holes that
  chain through every flag in some order, e.g. Red → White → Yellow → Blue →
  Red. That gives 4! = 24 rounds.
- **Knockout tournament.** After sign-up a raffle draws the bracket. Each
  match is one round of match play (fewer putts wins the hole, most holes wins
  the match, sudden death on a tie). Losers are out and the last two meet in
  the final. Early rounds use the shortest rounds and the final the longest.
- **Both players enter their own putts.** Both players in a match putt the
  same hole. When they're done, each taps their number of putts on their own
  phone at the same time, and the hole is scored once both are in. Either
  player can tap **Concede hole** instead.
- **Turns are announced.** "Anna, from White to Yellow, 6.1 meters." through
  any Home Assistant text-to-speech engine and speaker.
- **The target flag lights up.** Pick one light or switch per flag from a
  dropdown. The flag being played to turns on and the others turn off. All lights flash
  when the game ends.
- **Match-play leaderboard** on every phone: Ryder Cup style match status,
  the bracket, standings (matches and holes won–halved–lost), a TV mode for a
  big screen and all-time stats (titles, finals, matches, holes, aces).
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
   - **Flags and lights:** a color, name, par and the light or switch for
     each of the four flags. Use **Test** to check that the right lamp turns on.
   - **Announcements:** the speaker (media player) and the text-to-speech
     engine, e.g. `tts.google_translate_en_com` or Home Assistant Cloud. Use
     **Test speaker**.
   - **Distances** between the flags (defaults are your measured ones) and
     whether to show meters, feet or both.
   - **Rounds:** the 24 built-in rounds, or your own holes written as
     `R-W, W-Y, Y-B, B-R`.
4. **Save settings.**

Guests open `http://<pi-address>:8099/` on the same Wi-Fi. The QR code on the
Play and Leaderboard tabs links there. If the detected address is wrong, set
**Guest link** in Host → General.

## Playing a tournament

1. Guests join on the **Play** tab. The host can also add players who have no
   phone.
2. In **Host**, press **Draw and start**. The raffle shuffles everyone into a
   bracket.
3. Matches are played one at a time. Each match is announced ("Next match,
   semi-final: Anna versus Ben"). Each hole's target flag lights up and the
   hole is announced with its distance.
4. **Honor.** The player with the honor putts first. On the first hole a coin
   toss decides it ("Ann wins the coin toss and has the honor."). After that
   whoever won the last hole has the honor; a halved hole doesn't change it.
   The page shows who has the honor and lists them first.
5. **Entering putts.** Both players putt the hole. Then each one taps their
   number of putts on their own phone; the other player's count stays hidden
   until both are in, and a count can be changed until then. Anyone else can
   open **Enter putts for …** on their phone, and the host sees both panels.
   **Concede hole** gives the hole to the opponent right away. After each hole
   the result and match status are announced ("Cat wins the hole. Cat 2 up,
   dormie.").
6. **Match play**: the fewer putts wins the hole and the most holes wins the
   match. A match ends early once it's decided (e.g. "3&1"). If it's all
   square after four holes, it goes to sudden death on the next hole.
   The match is shown Ryder Cup style: the first putter plays in blue, the
   other in red, the status sits between them in the leader's color (`2 UP`,
   `AS` for all square, `DORMIE` when a player leads by as many holes as are
   left), and a strip shows the status after every hole.
7. The winner moves on and the loser is out. The final decides the champion,
   who gets announced while all the lights flash.

**How hard is each round?** Every round leaves out two opposite holes, so with
your distances there are three lengths: 12.8 m (no White–Yellow or Blue–Red
holes), 13.4 m and 16.4 m (includes the 6.1 m White–Yellow and the 4.2 m
White–Blue holes). With **Longer putts each round** (the default), the first
round uses the 12.8 m rounds and the final uses the 16.4 m ones, with the
rounds in between spread over the three lengths. Which of the rounds of that
length gets used is drawn at random.

**Not a power of two?** The bracket grows to the next power of two and the
raffle hands out byes. With 5 players the bracket has 8 slots: one
quarter-final is played and three players get a bye into the semi-finals.
That's 4 matches in all (always one less than the number of players). With 6
players there are two byes, with 7 there's one.

**Undo** takes back the last entry or concession, even across the end of a
match.
**Repeat** says the announcement again.

Open `http://<pi-address>:8099/#tv` on a TV or tablet for a big-screen view
with the QR code, the current player and the scorecard.

## Guests from the internet: `https://<your-ha>/golftournament/`

If your Home Assistant is reachable from the internet (for example
`https://xxx.domain.yyy`), guests can join at
`https://xxx.domain.yyy/golftournament/` and the QR code uses that link instead
of a local IP address. A small companion integration in this repository serves
that path and forwards it to the add-on.

1. Copy `custom_components/backyard_golf_public` into your Home Assistant
   `/config/custom_components/` folder (or add this repository in HACS as a
   custom repository of type *Integration*).
2. Add to `configuration.yaml`:

   ```yaml
   backyard_golf_public:
     # path: golftournament   # optional, the default
   ```

3. Restart Home Assistant.
4. In the add-on options, set a **Host PIN**. From the internet the Host tab
   always asks for it; without a PIN it only works from the sidebar or your
   home network.

The add-on reads the external URL from **Settings → System → Network**. In the
**Host** tab, *Guest link* picks between that public link and the local
address, and *Public path* must match `path` above.

What is exposed, and how it is protected:

- Only the golf page is public. It never sees your Home Assistant login or
  cookies; the integration strips them before forwarding.
- Joining needs the join code in the QR code. The code changes every 24 hours
  (or now, with **New code now** in the Host tab), so old QR photos stop
  working.
- Each phone gets a session that expires after 24 hours. Only joined phones
  can enter putts or concede, and only for themselves.
- Hosting from outside needs the Host PIN.
- Anyone with the link can still watch the leaderboard.

## Home Assistant entities

The add-on writes these entities and refreshes them every minute (they
reappear within a minute after Home Assistant restarts):

| Entity | State | Useful attributes |
| --- | --- | --- |
| `sensor.backyard_golf_status` | `lobby`, `playing`, `finished` | `mode`, `players`, `join_url` |
| `sensor.backyard_golf_current_player` | e.g. `Cat and Ann`, or `none` | `honor` (who putts first), `entered` (who has entered putts for this hole) |
| `sensor.backyard_golf_current_flag` | target flag number (0 when idle) | `flag_name`, `flag_color`, `from_flag`, `from_name`, `from_color`, `distance_m`, `par` |
| `sensor.backyard_golf_current_hole` | e.g. `White → Yellow` | `number`, `of`, `distance_m`, `from_color`, `to_color` |
| `sensor.backyard_golf_match` | e.g. `Anna vs Ben` | `round`, `score` (`2 up`), `leader` |
| `sensor.backyard_golf_tournament` | `playing`, `finished` or `none` | `round`, `champion`, `runner_up`, `remaining` |
| `sensor.backyard_golf_course` | round name | `holes`, `laps`, `sequence` |
| `sensor.backyard_golf_leader` | champion, or who leads the current match | `standings` (status, matches and holes W–H–L per player) |
| `sensor.backyard_golf_leaderboard` | last update time | `entity_picture` (the image) |

### Leaderboard image

The leaderboard, or the bracket during a tournament, is rendered as a PNG
every time a score changes:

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
  app/game.py              a match: holes, putt entry, concessions, match-play status
  app/tournament.py        raffle draw, knockout bracket, byes
  app/storage.py           settings, saved game, all-time stats (/data)
  app/ha.py                Home Assistant REST client
  app/render.py            leaderboard PNG
  app/main.py              web server, WebSocket, sensors, lights, TTS
  app/static/              the phone web app
tests/                     pytest tests for the game rules and stats
```
