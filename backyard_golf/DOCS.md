# Backyard Golf

Guests join a putting competition from their phones at
`http://<your-pi>:8099/`. Open the add-on from the sidebar and use the
**Host** tab to set each flag's color, light and par, the distances
between flags, the speaker and text-to-speech engine, and the rounds. Then
draw the knockout tournament. Every match is match play: both players enter their putts for each hole, or concede it.

## Options

- **Host PIN**: needed for the Host tab on the guest page. Without a PIN the
  Host tab only works from your home network. The sidebar panel never asks
  for it. Set one if guests join from the internet.
- **Log level**: how much the add-on logs.

## Joining

The QR code holds a join code that changes every 24 hours, and each phone's
session expires after 24 hours. To let guests join from the internet at
`https://<your-ha>/golftournament/`, install the companion integration
`backyard_golf_public` from the repository (see the README).

## Entities

`sensor.backyard_golf_status`, `_current_player`, `_current_hole`,
`_current_flag`, `_match`, `_tournament`, `_course`, `_leader` and
`_leaderboard` (its picture is the rendered bracket). The
image is also at `/local/backyard_golf/leaderboard.png` and
`http://<your-pi>:8099/leaderboard.png`.

See the repository README for full setup steps and dashboard examples.
