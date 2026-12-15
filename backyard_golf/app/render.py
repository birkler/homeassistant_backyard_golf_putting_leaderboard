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
ROW_ALT = (30, 72, 47)
TEXT = (240, 245, 240)
MUTED = (170, 200, 175)
GOLD = (250, 204, 21)
RED = (248, 113, 113)
GREEN = (134, 239, 172)

WIDTH = 960


@lru_cache(maxsize=16)
def font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for pattern in FONT_PATHS:
        try:
            return ImageFont.truetype(pattern.format("-Bold" if bold else ""), size)
        except OSError:
            continue
    return ImageFont.load_default(size)


def fmt_to_par(v: int) -> str:
    return "E" if v == 0 else f"{v:+d}"


def render_leaderboard(state: dict[str, Any], hole_names: dict[int, str]) -> bytes:
    rows = state.get("leaderboard") or []
    course = state.get("course")
    cur = state.get("current")
    status = state.get("status")

    row_h = 58
    header_h = 150
    height = header_h + 50 + max(1, len(rows)) * row_h + 50
    img = Image.new("RGB", (WIDTH, height), BG)
    d = ImageDraw.Draw(img)

    d.text((32, 22), "Backyard Golf", font=font(44, True), fill=TEXT)
    if course:
        sub = f"{course['name']}  ·  {len(course['sequence'])} holes"
    else:
        sub = "Waiting for players to join"
    d.text((34, 78), sub, font=font(24), fill=MUTED)
    if status == "playing" and cur:
        line = (f"Now: {cur['player']} on {hole_names.get(cur['hole'], 'Hole %d' % cur['hole'])}"
                f"  ({cur['step'] + 1}/{cur['steps']})")
        d.text((34, 110), line, font=font(26, True), fill=GOLD)
    elif status == "finished" and rows:
        winners = " & ".join(r["name"] for r in rows if r["pos"] == 1)
        d.text((34, 110), f"Winner: {winners}", font=font(26, True), fill=GOLD)
    elif status == "lobby":
        d.text((34, 110), f"{len(rows)} player(s) in the lobby", font=font(26, True), fill=GOLD)

    cols = [("#", 32), ("Player", 100), ("Thru", 520), ("Strokes", 620), ("Par", 750),
            ("Aces", 840)]
    y = header_h
    d.rectangle((16, y, WIDTH - 16, y + 44), fill=PANEL)
    for label, x in cols:
        d.text((x, y + 10), label, font=font(22, True), fill=MUTED)
    y += 50

    if not rows:
        d.text((100, y + 14), "No players yet", font=font(26), fill=MUTED)
    total = len(course["sequence"]) if course else 0
    for i, r in enumerate(rows):
        if i % 2:
            d.rectangle((16, y, WIDTH - 16, y + row_h), fill=ROW_ALT)
        ty = y + 14
        is_cur = bool(cur and cur["player_id"] == r["id"] and status == "playing")
        pos = ("T" if r.get("tied") else "") + str(r["pos"]) if r["thru"] else "-"
        d.text((32, ty), pos, font=font(26, True), fill=GOLD if r["pos"] == 1 and r["thru"]
               else TEXT)
        d.ellipse((100, ty + 4, 120, ty + 24), fill=r.get("color") or MUTED)
        name = r["name"] + ("  ◀" if is_cur else "")
        d.text((132, ty), name, font=font(26, True), fill=GOLD if is_cur else TEXT)
        thru = "F" if total and r["thru"] == total else str(r["thru"])
        d.text((520, ty), thru, font=font(26), fill=TEXT)
        d.text((620, ty), str(r["strokes"]), font=font(26), fill=TEXT)
        tp = r["to_par"]
        d.text((750, ty), fmt_to_par(tp) if r["thru"] else "-", font=font(26, True),
               fill=GREEN if tp < 0 else RED if tp > 0 else TEXT)
        d.text((840, ty), str(r["aces"]), font=font(26), fill=TEXT)
        y += row_h

    d.text((32, height - 36), time.strftime("Updated %H:%M:%S"), font=font(18), fill=MUTED)
    buf = io.BytesIO()
    img.save(buf, "PNG", optimize=True)
    return buf.getvalue()
