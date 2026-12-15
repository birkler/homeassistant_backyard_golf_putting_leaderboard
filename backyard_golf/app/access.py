"""Who may join and who may score.

The guest page can be reachable from the internet, so:

* Joining needs the current join code. The code is part of the QR link and
  changes every 24 hours (or when the host asks for a new one).
* Joining gives the phone a session token. Sessions expire after 24 hours;
  scanning a fresh QR code and typing the same name picks the player up again.
* Entering putts, conceding and repeating announcements need a valid session
  (any joined player) or the host.
"""

from __future__ import annotations

import json
import secrets
import time
from pathlib import Path
from typing import Any

LIFETIME = 24 * 3600
CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0/O, 1/I


class Access:
    def __init__(self, data_dir: str | Path, lifetime: int = LIFETIME) -> None:
        self.path = Path(data_dir) / "access.json"
        self.lifetime = lifetime
        try:
            data = json.loads(self.path.read_text())
        except (OSError, ValueError):
            data = {}
        self.code: str = data.get("code", "")
        self.code_created: float = float(data.get("code_created", 0))
        self.sessions: dict[str, dict[str, Any]] = data.get("sessions", {})
        self.current_code()

    def _save(self) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"code": self.code, "code_created": self.code_created,
                                   "sessions": self.sessions}))
        tmp.replace(self.path)

    # ------------------------------------------------------------- join code
    def current_code(self, now: float | None = None) -> str:
        now = time.time() if now is None else now
        if not self.code or now - self.code_created >= self.lifetime:
            self.new_code(now)
        return self.code

    def new_code(self, now: float | None = None) -> str:
        self.code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(6))
        self.code_created = time.time() if now is None else now
        self._prune(self.code_created)
        self._save()
        return self.code

    def code_expires(self) -> float:
        return self.code_created + self.lifetime

    def code_ok(self, code: str | None, now: float | None = None) -> bool:
        return bool(code) and str(code).strip().upper() == self.current_code(now)

    # -------------------------------------------------------------- sessions
    def new_session(self, player_id: str, now: float | None = None) -> str:
        now = time.time() if now is None else now
        token = secrets.token_urlsafe(18)
        self.sessions[token] = {"player_id": player_id, "created": now}
        self._prune(now)
        self._save()
        return token

    def player_for(self, token: str | None, now: float | None = None) -> str | None:
        """The player id behind a session token, or None if unknown or expired."""
        now = time.time() if now is None else now
        s = self.sessions.get(str(token or ""))
        if not s or now - s["created"] >= self.lifetime:
            return None
        return s["player_id"]

    def drop_player(self, player_id: str) -> None:
        self.sessions = {t: s for t, s in self.sessions.items() if s["player_id"] != player_id}
        self._save()

    def clear(self) -> None:
        self.sessions = {}
        self._save()

    def _prune(self, now: float) -> None:
        self.sessions = {t: s for t, s in self.sessions.items()
                         if now - s["created"] < self.lifetime}
