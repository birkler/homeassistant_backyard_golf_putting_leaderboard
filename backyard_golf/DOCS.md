# Backyard Golf

Guests join a putting competition from their phones at
`http://<your-pi>:8099/`. Open the add-on from the sidebar and use the
**Host** tab to pick a light and par for each of the four holes, the speaker
and text-to-speech engine for announcements, and the courses.

## Options

- **Host PIN**: needed for the Host tab on the guest page. Leave empty to let
  anyone host. The sidebar panel never asks for it.
- **Log level**: how much the add-on logs.

## Entities

`sensor.backyard_golf_status`, `_current_player`, `_current_hole`, `_course`,
`_leader` and `_leaderboard` (its picture is the rendered leaderboard). The
image is also at `/local/backyard_golf/leaderboard.png` and
`http://<your-pi>:8099/leaderboard.png`.

See the repository README for full setup steps and dashboard examples.
