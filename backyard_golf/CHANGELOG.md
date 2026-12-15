# Changelog

## 0.3.3

- Honor: a coin toss decides who putts first on the first hole. After that,
  whoever won the last hole has the honor; a halved hole keeps it where it
  was. The page shows who has the honor and lists them first, and the
  announcement says it ("Ann has the honor."). Both lines can be changed or
  turned off in the Host tab. `sensor.backyard_golf_current_player` has an
  `honor` attribute.

## 0.3.2

- Public guest link: with the companion integration `backyard_golf_public`,
  guests join at `https://<your-ha>/golftournament/`. The QR code uses Home
  Assistant's external URL instead of a local IP address.
- Join code in the QR code changes every 24 hours (or on demand from the
  Host tab). Phone sessions expire after 24 hours; only joined phones can
  enter putts or concede.
- Without a Host PIN, hosting only works from the sidebar or the home
  network.

## 0.3.1

- Golf terms: a start→target putt is a hole; the four cups are flags.
  Sensors: `current_hole` is now the hole (e.g. White → Yellow) and
  `current_flag` the target flag.

## 0.3.0

- Everything is match play: the stroke-play quick game and its leaderboard
  are gone. Standings and all-time stats count titles, finals, matches and
  holes won–halved–lost.
- Both players enter their own putt count for each hole at the same time,
  each on their own phone; the hole is scored once both are in.
- "Concede hole" button. Hole results and match status are announced.

## 0.2.0

- Flag colors per hole. Rounds are four start→end legs chained through all
  four flags (24 rounds), with distances shown and announced.
- Knockout tournament: raffle draw with byes, match play with sudden death,
  longer rounds later in the bracket, final and champion.
- Bracket on phones, in TV mode and in the leaderboard image. New sensors:
  current leg, match and tournament.
- Ryder Cup style match status: blue and red sides, UP / AS / DORMIE,
  final scores like 3&2, and a status strip for every leg.

## 0.1.0

- First version: join from phones, courses from four holes, turn announcements,
  hole lights, live leaderboard, all-time stats, Home Assistant sensors and a
  leaderboard image.
