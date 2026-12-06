"""The learner's side of Premium: connect this computer, read the balance, send a tutor message.

0.17.0 (item G): a computer no longer makes an account by itself. A parent signs in with Google (in the browser;
the server does the Google part), agrees to the consent notice, pays a small UPI amount and links this computer to
their child. The link (child's account + token) is kept in premium.json in the data folder, the token protected with
Windows' data protection like the other secrets. If the token stops working (say the file was copied to another
computer, or the data folder was reinstalled), the client asks the server again - it recognises a linked computer -
and otherwise the app asks for a parent's sign-in. The parent's own sign-in is held in memory only, for an hour.

Errors come back as PremiumError with a short code the screens can act on:
  offline, no_server, needs_sign_in, consent_needed, parent_signed_out, no_credits, level_not_ready, bad_subject,
  no_pictures, slow_down, ai_unavailable, ...
"""
from __future__ import annotations

import base64
import json
import secrets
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
    linked: bool = True
    student: str = ""          # the child's first name
    consent: str = "active"    # none, agreed, active, withdrawn

    @property
    def premium(self) -> bool:
        """Premium is on while there is credit; at zero the app goes back to Free."""
        return self.balance_paise > 0


@dataclass
class Hello:
    """What the server says about this computer at start-up."""
    state: str                         # "linked" or "needs_sign_in"
    account: str = ""
    balance_paise: int = 0
    student: str = ""
    consent: str = "none"
    levels: list[Level] = field(default_factory=list)
    legacy_balance_paise: int = 0      # credit from before accounts, offered to the parent
    notice_version: str = ""
    moved_paise: int = 0               # after linking: how much of that credit moved to the child

    @property
    def linked(self) -> bool:
        return self.state == "linked"


@dataclass
class SignIn:
    """A Google sign-in in progress: open `url` in the browser, then ask `sign_in_poll` until it says done."""
    id: str
    url: str
    poll_key: str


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

    def _save(self, account: str, token: str, student: str = "") -> None:
        blob = base64.b64encode(protect.protect(token.encode("utf-8"), "CamJr Premium")).decode("ascii")
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.state_file.with_suffix(".tmp")
        tmp.write_text(json.dumps({"server": self.server, "account": account, "token": blob, "linked": True,
                                   "student": student}, indent=1), encoding="utf-8")
        tmp.replace(self.state_file)

    def forget(self) -> None:
        """This computer is no longer linked (a parent removed it, or took consent back): drop the saved link."""
        try:
            self.state_file.unlink()
        except OSError:
            pass

    def saved_account(self) -> str | None:
        st = self._load()
        return st.get("account") if st.get("linked") else None

    def is_linked(self) -> bool:
        """Linked as far as this computer knows (it works offline); the server is asked at every start."""
        st = self._load()
        return bool(st.get("linked") and st.get("token"))

    def student_name(self) -> str:
        return str(self._load().get("student") or "")

    # ------------------------------------------------------------ http
    def _call(self, method: str, path: str, body: dict | None = None, token: str | None = None,
              headers: dict | None = None) -> dict:
        if not self.server:
            raise PremiumError("no_server", "Premium is not set up on this computer.")
        data = None if body is None else json.dumps(body).encode("utf-8")
        hdrs = {"Content-Type": "application/json", "Accept": "application/json",
                "User-Agent": f"CamJr/{self.app_version or 'dev'}", **(headers or {})}
        if token:
            hdrs["Authorization"] = f"Bearer {token}"
        req = urllib.request.Request(self.server + path, data=data, headers=hdrs, method=method)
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
        if not self.is_linked():
            # Not linked as far as this computer knows. The server may still recognise it (the app was reinstalled).
            if not self.hello().linked:
                raise PremiumError("needs_sign_in", "This computer is not linked to a CamJr account yet. "
                                   "A parent or guardian needs to sign in with Google.")
        try:
            return self._call(method, path, body, self._load().get("token"))
        except PremiumError as e:
            if e.code != "signed_out":
                raise
            if not self.hello().linked:             # removed by a parent, or consent was taken back
                raise PremiumError("needs_sign_in", "This computer is no longer linked to a CamJr account. "
                                   "A parent or guardian needs to sign in with Google.") from None
            return self._call(method, path, body, self._load().get("token"))

    # ------------------------------------------------------------ what the app uses
    def _device(self) -> dict:
        hashes = self._hashes if self._hashes is not None else device.device_hashes()
        if not hashes:
            raise PremiumError("no_device", "This computer's ID could not be read, so Premium can't start here.")
        return dict(hashes)

    def hello(self) -> Hello:
        """Ask the server about this computer. Linked: the link is saved (and works offline later). Not linked: the
        saved link, if any, is dropped, and the answer says how much old credit a parent could move to a child."""
        d = self._call("POST", "/v1/hello", {**self._device(), "app_version": self.app_version})
        return self._hello_from(d)

    def _hello_from(self, d: dict) -> Hello:
        if d.get("state") == "linked":
            name = str((d.get("student") or {}).get("first_name") or "")
            self._save(d["account"], d["token"], name)
            return Hello("linked", d["account"], int(d.get("balance_paise") or 0), name, str(d.get("consent") or "active"),
                         _levels(d.get("levels")), moved_paise=int(d.get("moved_paise") or 0))
        self.forget()
        return Hello("needs_sign_in", legacy_balance_paise=int(d.get("legacy_balance_paise") or 0),
                     notice_version=str(d.get("notice_version") or ""))

    def account(self) -> Account:
        d = self._authed("GET", "/v1/me")
        t = d.get("topup") or {}
        topup = Topup(bool(t.get("enabled")), tuple(int(a) for a in (t.get("amounts_paise") or [])),
                      int(t.get("min_paise") or 0), int(t.get("max_paise") or 0))
        return Account(d["account"], int(d.get("balance_paise") or 0), _levels(d.get("levels")), False,
                       list(d.get("recent") or []), topup, bool(d.get("blocked")), bool(d.get("linked", True)),
                       str((d.get("student") or {}).get("first_name") or ""), str(d.get("consent") or "active"))

    def start_topup(self, amount_paise: int) -> dict:
        """Ask the server for a payment link: {id, url, amount_paise, status, expires_at}."""
        return self._authed("POST", "/v1/topup", {"amount_paise": int(amount_paise)})

    def topup_status(self, topup_id: str) -> dict:
        """{id, status: created / paid / expired / cancelled, amount_paise, balance_paise}."""
        from urllib.parse import quote
        return self._authed("GET", f"/v1/topup/{quote(topup_id)}")

    # ------------------------------------------------------------ the parent (0.17.0)
    def notice(self) -> dict:
        """The consent notice the parent reads: {version, title, intro, points, consent_paise}."""
        return self._call("GET", "/v1/consent-notice")

    def sign_in_start(self) -> SignIn:
        """Ask for a Google sign-in. Open the returned url in the browser, then call sign_in_poll."""
        key = secrets.token_urlsafe(32)
        d = self._call("POST", "/v1/auth/start", {"poll_key": key})
        return SignIn(str(d["id"]), str(d["url"]), key)

    def sign_in_poll(self, s: SignIn) -> dict:
        """{status: pending|expired|failed|used|done}; done also has parent_token, email, name (handed over once)."""
        return self._call("GET", f"/v1/auth/poll/{s.id}", headers={"X-Poll-Key": s.poll_key})

    def parent_me(self, ptoken: str) -> dict:
        """{parent, notice_version, consent_paise, max_computers, students: [{account, first_name, birth_year, adult,
        consent, balance_paise, computers: [{id, label, linked_at, last_seen}]}]}"""
        return self._call("GET", "/v1/parent/me", token=ptoken)

    def parent_add_child(self, ptoken: str, first_name: str, birth_year: int, adult: bool = False) -> dict:
        return self._call("POST", "/v1/parent/students", {"first_name": first_name, "birth_year": int(birth_year),
                                                           "adult": bool(adult)}, token=ptoken)

    def parent_consent(self, ptoken: str, student: str, notice_version: str) -> dict:
        """Agree to the notice and get the payment link: {status, id, url, amount_paise, expires_at}."""
        return self._call("POST", "/v1/parent/consent", {"student": student, "agree": True,
                                                         "notice_version": notice_version}, token=ptoken)

    def parent_consent_status(self, ptoken: str, student: str) -> dict:
        """{status: none|agreed|active|withdrawn, payment: created|paid|expired|..., balance_paise}"""
        from urllib.parse import quote
        return self._call("GET", f"/v1/parent/consent/{quote(student)}", token=ptoken)

    def parent_link(self, ptoken: str, student: str, label: str = "", claim_legacy: bool = False) -> Hello:
        """Link THIS computer to the child (and move old credit if asked). Saved: the app is now linked."""
        d = self._call("POST", "/v1/parent/link", {"student": student, "label": label, "claim_legacy": bool(claim_legacy),
                                                   **self._device()}, token=ptoken)
        return self._hello_from(d)

    def parent_unlink(self, ptoken: str, link_id: str) -> dict:
        return self._call("POST", "/v1/parent/unlink", {"link": link_id}, token=ptoken)

    def parent_withdraw(self, ptoken: str, student: str) -> dict:
        """Take consent back: the child's profile and computer links are deleted on the server."""
        d = self._call("POST", "/v1/parent/withdraw", {"student": student}, token=ptoken)
        if self.saved_account() == student:
            self.forget()
        return d

    def send(self, level: str, subject: str, messages: list[dict], max_tokens: int | None = None) -> Reply:
        """level: lite / standard / premium. subject: MATH / ENG / SCI - each has its own model."""
        body = {"level": level, "subject": subject, "messages": messages}
        if max_tokens:
            body["max_tokens"] = int(max_tokens)
        d = self._authed("POST", "/v1/chat", body)
        return Reply(str(d.get("reply") or ""), int(d.get("charge_paise") or 0), int(d.get("balance_paise") or 0),
                     d.get("finish"))

    def lesson(self, body: dict, max_tokens: int | None = None) -> Reply:
        """0.18.0: one message of a lesson. The server builds the teaching brief from the published lesson; this
        computer only says which lesson (objective codes, session type, plan), what the student's own records say
        about those objectives (body["snapshot"]) and the chat so far."""
        d = self._authed("POST", "/v1/lesson", {**body, **({"max_tokens": int(max_tokens)} if max_tokens else {})})
        return Reply(str(d.get("reply") or ""), int(d.get("charge_paise") or 0), int(d.get("balance_paise") or 0),
                     d.get("finish"))


def client_for(ctx) -> PremiumClient:
    """The client for this app: server from Settings, connection file in the data folder."""
    from app.config import APP_VERSION
    return PremiumClient(server_url(ctx.settings), ctx.paths.root / "premium.json", APP_VERSION)
