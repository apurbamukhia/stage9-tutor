"""The learner's side of Premium: connect this computer, read the balance, send a tutor message.

The connection (account + token) is kept in premium.json in the data folder, the token protected with
Windows' data protection like the other secrets. If the token stops working (say the file was copied to
another computer), the client connects again by itself - the server recognises the computer, so the
balance is the same.

Errors come back as PremiumError with a short code the screens can act on:
  offline, no_server, no_credits, level_not_ready, bad_subject, no_pictures, slow_down, ai_unavailable, ...
"""
from __future__ import annotations

import base64
import json
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

from app.core import protect
from app.premium import device

TIMEOUT = 150   # the server waits up to 120 s for the AI


class PremiumError(Exception):
    def __init__(self, code: str, message: str, status: int = 0, data: dict | None = None):
        super().__init__(message)
        self.code = code
        self.status = status
        self.data = data or {}


@dataclass
class Level:
    id: str
    name: str
    images: bool
    estimate_paise: int
    ready: bool
    subjects: tuple[str, ...] = ()      # subject codes (MATH, ENG, SCI) this level has a model for

    def serves(self, subject: str) -> bool:
        return subject in self.subjects


@dataclass
class Topup:
    """Topping up with UPI (0.16.8): what the server allows, from /v1/me."""
    enabled: bool = False
    amounts_paise: tuple[int, ...] = ()
    min_paise: int = 0
    max_paise: int = 0


@dataclass
class Account:
    account: str
    balance_paise: int
    levels: list[Level] = field(default_factory=list)
    new_account: bool = False
    recent: list[dict] = field(default_factory=list)
    topup: Topup = field(default_factory=Topup)
    blocked: bool = False

    @property
    def premium(self) -> bool:
        """Premium is on while there is credit; at zero the app goes back to Free."""
        return self.balance_paise > 0


@dataclass
class Reply:
    text: str
    charge_paise: int
    balance_paise: int
    finish: str | None = None


def _levels(raw) -> list[Level]:
    out = []
    for lv in raw or []:
        out.append(Level(str(lv.get("id", "")), str(lv.get("name", "")), bool(lv.get("images")),
                         int(lv.get("estimate_paise") or 0), bool(lv.get("ready")),
                         tuple(str(s) for s in (lv.get("subjects") or []))))
    return out


def server_url(settings) -> str:
    """The credits server address: the one in Settings (set in the Studio, or brought by a content pack),
    otherwise the owner's own server."""
    from app.premium import DEFAULT_SERVER, canonical_server
    data = getattr(settings, "data", settings) or {}
    return canonical_server(((data.get("premium") or {}).get("server")) or DEFAULT_SERVER)


class PremiumClient:
    def __init__(self, server: str, state_file: Path, app_version: str = "", opener=None, hashes=None):
        self.server = (server or "").strip().rstrip("/")
        self.state_file = Path(state_file)
        self.app_version = app_version
        self._open = opener or urllib.request.urlopen
        self._hashes = hashes      # tests pass their own; otherwise read from this computer

    # ------------------------------------------------------------ the connection file
    def _load(self) -> dict:
        try:
            st = json.loads(self.state_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        from app.premium import canonical_server
        if canonical_server(st.get("server")) != canonical_server(self.server):    # old and new address = same server
            return {}
        try:
            st["token"] = protect.unprotect(base64.b64decode(st.get("token", ""))).decode("utf-8")
        except (protect.ProtectError, ValueError):
            return {}
        return st

    def _save(self, account: str, token: str) -> None:
        blob = base64.b64encode(protect.protect(token.encode("utf-8"), "CamJr Premium")).decode("ascii")
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.state_file.with_suffix(".tmp")
        tmp.write_text(json.dumps({"server": self.server, "account": account, "token": blob}, indent=1), encoding="utf-8")
        tmp.replace(self.state_file)

    def saved_account(self) -> str | None:
        return self._load().get("account")

    # ------------------------------------------------------------ http
    def _call(self, method: str, path: str, body: dict | None = None, token: str | None = None) -> dict:
        if not self.server:
            raise PremiumError("no_server", "Premium is not set up on this computer.")
        data = None if body is None else json.dumps(body).encode("utf-8")
        headers = {"Content-Type": "application/json", "Accept": "application/json",
                   "User-Agent": f"CamJr/{self.app_version or 'dev'}"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        req = urllib.request.Request(self.server + path, data=data, headers=headers, method=method)
        try:
            with self._open(req, timeout=TIMEOUT) as r:
                return json.loads(r.read().decode("utf-8") or "{}")
        except urllib.error.HTTPError as exc:
            try:
                payload = json.loads(exc.read().decode("utf-8") or "{}")
            except ValueError:
                payload = {}
            raise PremiumError(str(payload.get("error") or f"http_{exc.code}"),
                               str(payload.get("message") or f"The credits server answered {exc.code}."),
                               exc.code, payload) from None
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise PremiumError("offline", "Can't reach the tutor right now. Check the internet connection.") from exc
        except ValueError as exc:
            raise PremiumError("bad_reply", "The credits server sent something unexpected.") from exc

    def _authed(self, method: str, path: str, body: dict | None = None) -> dict:
        st = self._load()
        if not st.get("token"):
            self.hello()
            st = self._load()
        try:
            return self._call(method, path, body, st.get("token"))
        except PremiumError as e:
            if e.code != "signed_out":
                raise
            self.hello()                                   # the server knows this computer: same account
            return self._call(method, path, body, self._load().get("token"))

    # ------------------------------------------------------------ what the app uses
    def hello(self) -> Account:
        hashes = self._hashes if self._hashes is not None else device.device_hashes()
        if not hashes:
            raise PremiumError("no_device", "This computer's ID could not be read, so Premium can't start here.")
        d = self._call("POST", "/v1/hello", {**hashes, "app_version": self.app_version})
        self._save(d["account"], d["token"])
        return Account(d["account"], int(d.get("balance_paise") or 0), _levels(d.get("levels")), bool(d.get("new_account")))

    def account(self) -> Account:
        d = self._authed("GET", "/v1/me")
        t = d.get("topup") or {}
        topup = Topup(bool(t.get("enabled")), tuple(int(a) for a in (t.get("amounts_paise") or [])),
                      int(t.get("min_paise") or 0), int(t.get("max_paise") or 0))
        return Account(d["account"], int(d.get("balance_paise") or 0), _levels(d.get("levels")), False,
                       list(d.get("recent") or []), topup, bool(d.get("blocked")))

    def start_topup(self, amount_paise: int) -> dict:
        """Ask the server for a payment link: {id, url, amount_paise, status, expires_at}."""
        return self._authed("POST", "/v1/topup", {"amount_paise": int(amount_paise)})

    def topup_status(self, topup_id: str) -> dict:
        """{id, status: created / paid / expired / cancelled, amount_paise, balance_paise}."""
        from urllib.parse import quote
        return self._authed("GET", f"/v1/topup/{quote(topup_id)}")

    def send(self, level: str, subject: str, messages: list[dict], max_tokens: int | None = None) -> Reply:
        """level: lite / standard / premium. subject: MATH / ENG / SCI - each has its own model."""
        body = {"level": level, "subject": subject, "messages": messages}
        if max_tokens:
            body["max_tokens"] = int(max_tokens)
        d = self._authed("POST", "/v1/chat", body)
        return Reply(str(d.get("reply") or ""), int(d.get("charge_paise") or 0), int(d.get("balance_paise") or 0),
                     d.get("finish"))


def client_for(ctx) -> PremiumClient:
    """The client for this app: server from Settings, connection file in the data folder."""
    from app.config import APP_VERSION
    return PremiumClient(server_url(ctx.settings), ctx.paths.root / "premium.json", APP_VERSION)
