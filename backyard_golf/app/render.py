"""Render the leaderboard as a PNG for the Home Assistant image/camera."""

from __future__ import annotations

import io
import time
from functools import lru_cache
from typing import Any

from PIL import Image, ImageDraw, ImageFont

FONT_PATHS = [
    "/usr/share/fonts/dejavu/DejaVuSans{}.ttf",  # Alpine (font-dejavu)
    "/usr/share/fonts/truetype/dejavu/DejaVuSans{}.ttf",  # Debian/Ubuntu
]

BG = (16, 44, 28)
PANEL = (24, 62, 40)
TEXT = (240, 245, 240)
MUTED = (170, 200, 175)
GOLD = (250, 204, 21)

WIDTH = 960


@lru_cache(maxsize=16)
def font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for pattern in FONT_PATHS:
        try:
            return ImageFont.truetype(pattern.format("-Bold" if bold else ""), size)
        except OSError:
            continue
    return ImageFont.load_default(size)


FLAG_RGB = {"red": (239, 68, 68), "white": (245, 245, 245), "yellow": (250, 204, 21),
            "blue": (59, 130, 246)}


SIDE = [(29, 78, 216), (200, 16, 46)]
GREY = (75, 85, 99)


def draw_ryder(d: ImageDraw.ImageDraw, x: int, y: int, match: dict[str, Any],
               res: dict[str, Any], label: str) -> None:
    """Ryder Cup style bar: [ BLUE NAME | 2 UP | RED NAME ] plus status per leg."""
    a, b = match["players"]
    side = {a["id"]: SIDE[0], b["id"]: SIDE[1]}
    name_w, stat_w, h = 230, 110, 46
    d.rectangle((x, y, x + name_w, y + h), fill=SIDE[0])
    d.text((x + 12, y + h / 2), a["name"].upper()[:14], font=font(24, True), fill=TEXT, anchor="lm")
    sx = x + name_w
    d.rectangle((sx, y, sx + stat_w, y + h), fill=side.get(res["leader"], GREY))
    d.text((sx + stat_w / 2, y + h / 2), res["text"], font=font(26, True), fill=TEXT, anchor="mm")
    bx = sx + stat_w
    d.rectangle((bx, y, bx + name_w, y + h), fill=SIDE[1])
    d.text((bx + name_w - 12, y + h / 2), b["name"].upper()[:14], font=font(24, True), fill=TEXT,
           anchor="rm")
    d.line((sx, y, sx, y + h), fill=TEXT, width=3)
    d.line((bx, y, bx, y + h), fill=TEXT, width=3)
    sub = "DORMIE" if res["dormie"] else f"THRU {res['thru']}" if res["thru"] else ""
    d.text((bx + name_w + 20, y + 2), label.upper(), font=font(18, True), fill=GOLD)
    d.text((bx + name_w + 20, y + 24), sub, font=font(18, True), fill=GOLD if res["dormie"] else MUTED)
    cx = x
    for run in res["running"]:
        if run:
            d.rounded_rectangle((cx, y + h + 8, cx + 40, y + h + 34), radius=5,
                                fill=side.get(run["leader"], GREY))
            d.text((cx + 20, y + h + 21), str(run["lead"]) if run["leader"] else "AS",
                   font=font(16, True), fill=TEXT, anchor="mm")
        else:
            d.rounded_rectangle((cx, y + h + 8, cx + 40, y + h + 34), radius=5,
                                outline=(60, 100, 75))
        cx += 46


def render_bracket(tour: dict[str, Any], match: dict[str, Any],
                   hole_names: dict[int, str], distance: str = "") -> bytes:
    """Knockout bracket plus the match being played."""
    rounds = tour["rounds"]
    n_rounds = len(rounds)
    first = len(rounds[0])
    box_w, box_h, gap_y = 230, 64, 14
    col_w = box_w + 50
    top = 230
    height = max(top + first * (box_h + gap_y) + 50, 420)
    width = max(WIDTH, 40 + n_rounds * col_w)
    img = Image.new("RGB", (width, height), BG)
    d = ImageDraw.Draw(img)

    d.text((32, 22), "Backyard Golf Tournament", font=font(40, True), fill=TEXT)
    cur = match.get("current") if match else None
    res = match.get("result") if match else None
    if tour["champion_name"]:
        d.text((34, 76), f"Champion: {tour['champion_name']}", font=font(30, True), fill=GOLD)
    elif cur and res:
        draw_ryder(d, 32, 70, match, res, tour["current_round"])
        d.text((34, 162), f"Now: {cur['player']}, {hole_names.get(cur['from_hole'], '')} → "
               f"{hole_names.get(cur['hole'], '')}" + (f", {distance}" if distance else ""),
               font=font(22), fill=MUTED)
    elif tour["status"] == "finished":
        d.text((34, 76), "Tournament ended", font=font(26, True), fill=MUTED)

    centers: list[list[float]] = []
    for r, rnd in enumerate(rounds):
        x = 32 + r * col_w
        d.text((x, top - 34), tour["round_names"][r], font=font(20, True), fill=MUTED)
        cs = []
        for i, m in enumerate(rnd):
            if r == 0:
                cy = top + i * (box_h + gap_y) + box_h / 2
            else:
                cy = (centers[r - 1][2 * i] + centers[r - 1][2 * i + 1]) / 2
            cs.append(cy)
            y0 = cy - box_h / 2
            outline = GOLD if m["current"] else (60, 100, 75)
            d.rounded_rectangle((x, y0, x + box_w, y0 + box_h), radius=10, fill=PANEL,
                                outline=outline, width=3 if m["current"] else 1)
            for k, (pid, name) in enumerate(((m["a"], m["a_name"]), (m["b"], m["b_name"]))):
                label = name or ("bye" if m["bye"] and k == 1 else "—")
                won = m["winner"] and m["winner"] == pid
                lost = m["winner"] and pid and not won
                d.text((x + 12, y0 + 6 + k * 29), label[:18], font=font(21, bool(won)),
                       fill=GOLD if won else MUTED if lost or not name else TEXT)
            if m["result"] and m["result"] != "bye":
                d.text((x + box_w - 12, y0 + box_h / 2), m["result"][:12], font=font(16),
                       fill=MUTED, anchor="rm")
            if r > 0:
                for pc in (centers[r - 1][2 * i], centers[r - 1][2 * i + 1]):
                    px = x - 50  # right edge of the previous round's box
                    d.line((px, pc, px + 25, pc, px + 25, cy, x, cy), fill=(60, 100, 75),
                           width=2)
        centers.append(cs)

    d.text((32, height - 36), time.strftime("Updated %H:%M:%S"), font=font(18), fill=MUTED)
    buf = io.BytesIO()
    img.save(buf, "PNG", optimize=True)
    return buf.getvalue()


def render_lobby(players: list[dict[str, Any]]) -> bytes:
    """Before the draw: who has signed up."""
    row_h = 46
    height = 170 + max(1, len(players)) * row_h + 40
    img = Image.new("RGB", (WIDTH, height), BG)
    d = ImageDraw.Draw(img)
    d.text((32, 22), "Backyard Golf Tournament", font=font(40, True), fill=TEXT)
    d.text((34, 78), f"{len(players)} player(s) signed up · waiting for the draw",
           font=font(26, True), fill=GOLD)
    y = 140
    if not players:
        d.text((34, y), "Scan the QR code to join!", font=font(26), fill=MUTED)
    for p in players:
        d.ellipse((34, y + 8, 56, y + 30), fill=p.get("color") or MUTED)
        d.text((70, y + 4), p["name"], font=font(26, True), fill=TEXT)
        y += row_h
    d.text((32, height - 36), time.strftime("Updated %H:%M:%S"), font=font(18), fill=MUTED)
    buf = io.BytesIO()
    img.save(buf, "PNG", optimize=True)
    return buf.getvalue()
