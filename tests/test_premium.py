"""v0.16.0 Premium step 1: computer IDs, the learner's client and the Studio's admin client.

The end-to-end tests run the real credits server (server/src/index.js) on a local database with
server/test/dev_server.mjs; they are skipped when Node or the server's packages are not installed
(cd server && npm install)."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from app.premium import device, rupees
from app.premium.admin import AdminClient
from app.premium.client import PremiumClient, PremiumError

ROOT = Path(__file__).resolve().parents[1]
SERVER = ROOT / "server"


def test_rupees():
    assert rupees(8460) == "₹84.60"
    assert rupees(5) == "₹0.05"
    assert rupees(0) == "₹0.00"
    assert rupees(None) == "₹0.00"
    assert rupees(-250) == "-₹2.50"
    assert rupees(1234567) == "₹12,345.67"


def test_dummy_and_bad_ids_are_ignored():
    assert device.clean_id("{6b0e3b8c-2e1f-4a34-9c5d-7a1d3e9f5b21}") == "6B0E3B8C-2E1F-4A34-9C5D-7A1D3E9F5B21"
    for bad in (None, "", "not-a-uuid", "00000000-0000-0000-0000-000000000000",
                "FFFFFFFF-FFFF-FFFF-FFFF-FFFFFFFFFFFF", "03000200-0400-0500-0006-000700080009",
                "11111111-1111-1111-1111-111111111111"):
        assert device.clean_id(bad) is None


def test_hashes_are_stable_and_never_the_raw_id(monkeypatch):
    monkeypatch.setattr(device.sys, "platform", "linux")
    monkeypatch.setenv("CAMJR_DEVICE_WIN", "6B0E3B8C-2E1F-4A34-9C5D-7A1D3E9F5B21")
    monkeypatch.setenv("CAMJR_DEVICE_BOARD", "00000000-0000-0000-0000-000000000000")   # dummy -> left out
    h = device.device_hashes(refresh=True)
    assert set(h) == {"win"}
    assert len(h["win"]) == 64 and "6b0e3b8c" not in h["win"]
    assert h == device.device_hashes(refresh=True)
    assert device.hashed("win", "ABC") != device.hashed("board", "ABC")


def test_the_owners_server_is_used_unless_settings_say_otherwise():
    from app.premium import DEFAULT_SERVER
    from app.premium.client import server_url
    assert DEFAULT_SERVER.startswith("https://")
    assert server_url({}) == DEFAULT_SERVER
    assert server_url({"premium": {"server": ""}}) == DEFAULT_SERVER
    assert server_url({"premium": {"server": "https://other.example.dev/"}}) == "https://other.example.dev"


def test_a_content_pack_brings_the_studios_server_to_a_learner(tmp_path):
    from app.config import Settings
    from app.core import content
    st = Settings(tmp_path / "settings.json")
    content.set_role(st, "student")
    assert content.adopt_premium_server(st, {"premium_server": "https://credits.example.dev/"})
    assert st.data["premium"]["server"] == "https://credits.example.dev"
    assert not content.adopt_premium_server(st, {"premium_server": "http://not-safe.example"})
    assert not content.adopt_premium_server(st, {})
    assert Settings(tmp_path / "settings.json").data["premium"]["server"] == "https://credits.example.dev"
    studio = Settings(tmp_path / "studio.json")
    content.set_role(studio, "studio")
    assert not content.adopt_premium_server(studio, {"premium_server": "https://credits.example.dev"})


def _models(s, prefix="test"):
    for lv in s["levels"]:
        lv["models"] = {code: f"{prefix}/{lv['id']}-{code.lower()}" for code in ("MATH", "ENG", "SCI")}
    return s


def test_no_server_means_premium_is_off(tmp_path):
    c = PremiumClient("", tmp_path / "premium.json", hashes={"win": "a" * 64})
    with pytest.raises(PremiumError) as e:
        c.hello()
    assert e.value.code == "no_server"


def test_unreachable_server_says_offline(tmp_path):
    c = PremiumClient("http://127.0.0.1:9", tmp_path / "premium.json", hashes={"win": "a" * 64})
    with pytest.raises(PremiumError) as e:
        c.hello()
    assert e.value.code == "offline"


# ---------------------------------------------------------------- against the real server code
@pytest.fixture(scope="module")
def server():
    if not shutil.which("node") or not (SERVER / "node_modules" / "miniflare").exists():
        pytest.skip("Node and server/node_modules are needed (cd server && npm install)")
    p = subprocess.Popen(["node", str(SERVER / "test" / "dev_server.mjs")], cwd=SERVER,
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    line = p.stdout.readline()
    if not line:
        p.kill()
        pytest.fail("the local credits server did not start")
    info = json.loads(line)
    # The server's default starter credit is now 0 (3 Dec 2026); these tests were written with ₹100.
    import tempfile
    a = AdminClient(info["url"], Path(tempfile.mkdtemp()) / "premium_admin.json", "test")
    a.save_key(info["admin_key"])
    st = a.settings()
    assert st["starter_paise"] == 0
    a.save_settings({**st, "starter_paise": 10000})
    yield info
    p.stdin.close()
    try:
        p.wait(timeout=20)
    except subprocess.TimeoutExpired:
        p.kill()


def _hashes(name):
    return {"win": device.hashed("win", name), "board": device.hashed("board", name + "-board")}


def _admin(server, tmp_path) -> AdminClient:
    a = AdminClient(server["url"], tmp_path / "premium_admin.json", "test")
    a.save_key(server["admin_key"])
    return a


def _browser(sign_in, email):
    """Play the parent's browser for a sign-in: follow begin to the (fake) Google address, then come back with a code."""
    import urllib.error
    import urllib.parse
    import urllib.request

    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a, **k):
            return None
    opener = urllib.request.build_opener(NoRedirect)
    try:
        opener.open(sign_in.url, timeout=10)
        raise AssertionError("expected a redirect to Google")
    except urllib.error.HTTPError as e:
        loc = urllib.parse.urlparse(e.headers["location"])
    q = urllib.parse.parse_qs(loc.query)
    assert loc.netloc == "accounts.google.com" and q["scope"] == ["openid email profile"]
    back = urllib.parse.urlparse(q["redirect_uri"][0])
    url = f"{back.scheme}://{back.netloc}{back.path}?" + urllib.parse.urlencode({"code": f"ok:{email}:{q['nonce'][0]}", "state": q["state"][0]})
    return urllib.request.urlopen(url, timeout=10).read().decode()


def _parent_token(server, email, client=None, tmp_path=None):
    """A parent signs in with (fake) Google through the client; returns the parent token."""
    c = client or PremiumClient(server["url"], tmp_path / "parent-only.json", "0.17.0", hashes=_hashes("parent-pc"))
    si = c.sign_in_start()
    assert c.sign_in_poll(si)["status"] == "pending"
    assert email in _browser(si, email)
    done = c.sign_in_poll(si)
    assert done["status"] == "done" and done["email"] == email
    return done["parent_token"]


def _family(server, tmp_path, name, child="Asha", email=None, adm=None, state_file=None):
    """What a family does, end to end: parent signs in, adds the child, agrees, pays, links this computer.
    Returns (client, Hello, parent_token, child account)."""
    adm = adm or _admin(server, tmp_path)
    c = PremiumClient(server["url"], state_file or tmp_path / name / "premium.json", "0.17.0", hashes=_hashes(name))
    email = email or f"{name}@example.com"
    pt = _parent_token(server, email, c)
    kid = c.parent_add_child(pt, child, 2012)["students"][-1]["account"]
    notice = c.notice()
    link = c.parent_consent(pt, kid, notice["version"])
    _pay(server, link["id"])
    assert c.parent_consent_status(pt, kid)["status"] == "active"
    h = c.parent_link(pt, kid, label=name)
    assert h.linked
    return c, h, pt, kid


def test_a_computer_needs_a_parent_then_keeps_its_link_after_a_reinstall(server, tmp_path):
    c = PremiumClient(server["url"], tmp_path / "a" / "premium.json", "0.17.0", hashes=_hashes("pc-1"))
    h = c.hello()
    assert not h.linked and h.state == "needs_sign_in" and not c.is_linked()
    with pytest.raises(PremiumError) as e:                 # no account is made by itself any more
        c.account()
    assert e.value.code == "needs_sign_in"
    c, h, pt, kid = _family(server, tmp_path, "pc-1", child="Asha")
    assert h.linked and h.student == "Asha" and h.consent == "active" and c.is_linked() and c.student_name() == "Asha"
    # starter credit 10000 (set by the fixture) + the parent's consent payment of ₹10 becomes the child's credit
    assert h.balance_paise == 11000 and c.account().premium and c.saved_account() == kid
    assert "token" in (tmp_path / "pc-1" / "premium.json").read_text(encoding="utf-8")
    # "Reinstall": a fresh data folder on the same computer is recognised, no parent needed.
    again = PremiumClient(server["url"], tmp_path / "b" / "premium.json", "0.17.0", hashes=_hashes("pc-1"))
    assert not again.is_linked()
    assert again.account().account == kid                  # the first call asks the server and finds the link
    assert again.is_linked()
    other = PremiumClient(server["url"], tmp_path / "c" / "premium.json", hashes=_hashes("pc-2")).hello()
    assert not other.linked


def test_admin_sets_levels_then_messages_are_charged_and_stop_at_zero(server, tmp_path):
    adm = _admin(server, tmp_path)
    assert adm.health()["ok"]
    s = _models(adm.settings())
    assert s["margin"] == 2.5                       # owner, 5 Dec 2026
    s["test_price_paise"] = 2500
    adm.save_settings(s)

    c, h, pt, kid = _family(server, tmp_path, "pc-3")
    acc = c.account()
    assert all(lv.ready for lv in acc.levels)
    assert [lv.name for lv in acc.levels] == ["Lite", "Standard", "Premium"]
    assert all(lv.serves("MATH") and lv.serves("ENG") and lv.serves("SCI") for lv in acc.levels)
    r = c.send("standard", "MATH", [{"role": "user", "content": "What is 2 + 2?"}])
    assert "test/standard-math" in r.text and "2 + 2" in r.text
    r2 = c.send("standard", "ENG", [{"role": "user", "content": "What is a noun?"}])
    assert "test/standard-eng" in r2.text
    # fake AI cost 0.001 USD x 90 x 100 x 2.5 = 22.5 -> 23 paise
    assert r.charge_paise == 23 and r2.balance_paise == 11000 - 46
    # A free model's message is charged the test price, never more than what is left.
    total = r2.balance_paise
    while total > 0:
        r = c.send("premium", "SCI", [{"role": "user", "content": "free please"}])
        assert r.charge_paise == min(2500, total)
        total = r.balance_paise
    with pytest.raises(PremiumError) as e:
        c.send("lite", "MATH", [{"role": "user", "content": "one more"}])
    assert e.value.code == "no_credits"
    assert not c.account().premium

    # The owner adds ₹50 from the Studio: Premium is back.
    assert adm.credit(acc.account, 5000, "test") == 5000
    assert c.account().premium
    adm.note(acc.account, "Mary")
    row = next(a for a in adm.accounts() if a["id"] == acc.account)
    assert row["note"] == "Mary" and row["messages"] >= 2
    u = adm.usage()
    assert u["messages"] >= 2 and u["stuck_holds"] == 0
    s["test_price_paise"] = 0
    adm.save_settings(s)


def test_a_broken_token_reconnects_to_the_same_account(server, tmp_path):
    f = tmp_path / "premium.json"
    c, h, pt, kid = _family(server, tmp_path, "pc-4", state_file=f)
    first = h.account
    st = json.loads(f.read_text(encoding="utf-8"))
    import base64
    from app.core import protect
    st["token"] = base64.b64encode(protect.protect(b"S9-AAAA-AAAA.forged")).decode("ascii")
    f.write_text(json.dumps(st), encoding="utf-8")
    assert c.account().account == first


def test_pictures_only_on_levels_that_see_them(server, tmp_path):
    adm = _admin(server, tmp_path)
    adm.save_settings(_models(adm.settings()))
    c, *_ = _family(server, tmp_path, "pc-5")
    pic = [{"role": "user", "content": [{"type": "text", "text": "Look"},
                                        {"type": "image_url", "image_url": {"url": "data:image/png;base64,iVBORw0KGgo="}}]}]
    with pytest.raises(PremiumError) as e:
        c.send("lite", "SCI", pic)
    assert e.value.code == "no_pictures"
    assert c.send("standard", "SCI", pic).charge_paise > 0


def test_a_subject_without_a_model_is_not_offered(server, tmp_path):
    adm = _admin(server, tmp_path)
    s = _models(adm.settings())
    s["levels"][2]["models"]["SCI"] = ""
    adm.save_settings(s)
    c, *_ = _family(server, tmp_path, "pc-6")
    prem = next(lv for lv in c.account().levels if lv.id == "premium")
    assert prem.subjects == ("MATH", "ENG") and not prem.serves("SCI")
    with pytest.raises(PremiumError) as e:
        c.send("premium", "SCI", [{"role": "user", "content": "What is a cell?"}])
    assert e.value.code == "level_not_ready"
    adm.save_settings(_models(s))


def test_wrong_admin_key_is_refused(server, tmp_path):
    a = AdminClient(server["url"], tmp_path / "k.json")
    a.save_key("x" * 30)
    with pytest.raises(PremiumError) as e:
        a.accounts()
    assert e.value.code == "not_admin"
    with pytest.raises(PremiumError):
        a.save_key("short")


def test_studio_levels_dialog_round_trip():
    pytest.importorskip("PySide6")
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from app.ui.premium_ui import SUGGESTED_MODELS, LevelsDialog
    blank = {"MATH": "", "ENG": "", "SCI": ""}
    src = {"margin": 2.5, "inr_per_usd": 90, "starter_paise": 0, "test_price_paise": 0, "rate_per_minute": 20,
           "levels": [{"id": "lite", "name": "Lite", "models": dict(blank), "images": False, "thinking": "low",
                       "max_tokens": 2000, "reserve_paise": 300, "estimate_paise": 50},
                      {"id": "standard", "name": "Standard", "models": dict(blank), "images": True, "thinking": "medium",
                       "max_tokens": 4000, "reserve_paise": 1500, "estimate_paise": 500},
                      {"id": "premium", "name": "Premium", "models": {**blank, "ENG": "x/y"}, "images": True,
                       "thinking": "high", "max_tokens": 8000, "reserve_paise": 5000, "estimate_paise": 2000}]}
    d = LevelsDialog(None, src)
    # Rows are subjects (Mathematics, English, Science), columns are levels.
    assert d.models.rowCount() == 3 and d.models.columnCount() == 3
    assert d.models.item(1, 2).text() == "x/y"
    assert "₹2.50" in d.margin_note.text()
    d.models.item(0, 0).setText("openai/gpt-4o-mini")
    d.margin.setValue(3.0)
    d.thinking[0].setCurrentText("off")
    d.test.setValue(0.5)
    out = d.result_settings()
    assert out["margin"] == 3.0 and "₹3.00" in d.margin_note.text()
    assert out["levels"][0]["models"] == {"MATH": "openai/gpt-4o-mini", "ENG": "", "SCI": ""}
    assert out["levels"][0]["thinking"] == "off" and out["levels"][2]["thinking"] == "high"
    assert out["levels"][1]["images"] is True and out["levels"][2]["reserve_paise"] == 5000
    assert out["test_price_paise"] == 50 and out["starter_paise"] == 0
    d._suggest()
    out = d.result_settings()
    for lv in out["levels"]:
        assert lv["models"] == SUGGESTED_MODELS[lv["id"]] and lv["images"] is True
    # Every level steps up: no subject uses the same model in Lite as in Premium.
    for code in ("MATH", "ENG", "SCI"):
        assert len({SUGGESTED_MODELS[lv][code] for lv in ("lite", "standard", "premium")}) >= 2
        assert SUGGESTED_MODELS["lite"][code] != SUGGESTED_MODELS["premium"][code]
    d.table.item(0, 3).setText("lots")
    with pytest.raises(ValueError):
        d.result_settings()
    d.deleteLater()
    app.processEvents()


def test_studio_settings_card_connects_and_adds_credit(server, tmp_path, monkeypatch):
    """CamJr Studio: Settings > Premium credits - save address and key, test, set levels, add credit."""
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication, QDialog, QInputDialog
    QApplication.instance() or QApplication([])
    import faulthandler
    from app import edition
    from app.config import Paths, Settings
    from app.core import content
    from app.db.connection import Database
    from app.ui import premium_ui
    from app.ui.main_window import MainWindow
    from app.ui.widgets import AppContext
    monkeypatch.setattr(edition, "EDITION", "studio")
    said = []
    monkeypatch.setattr(premium_ui, "info", lambda p, t, m: said.append(("info", m)))
    monkeypatch.setattr(premium_ui, "warn", lambda p, t, m: said.append(("warn", m)))
    paths = Paths(tmp_path / "studio")
    paths.ensure()
    settings = Settings(paths.settings)
    settings.set("wellbeing", {"enabled": False})
    settings.set("updates", {"auto_check": False})
    db = Database(paths)
    db.open()
    win = MainWindow(AppContext(paths, settings, db))
    try:
        master = tmp_path / "master"
        master.mkdir()
        content.save(settings, folder=str(master))
        page = win.pages["settings"]
        page.refresh()
        cardw = page.premium_card
        assert cardw is not None and not cardw.frame.isHidden()
        assert "Not set up" in cardw.state.text()
        # 0.16.8: Studio Settings are content-only - no privacy notice, copy-paste tutor card or learner cards.
        assert page.lean and page.prov == {} and page.counts is None and page.mode_label is None
        from PySide6.QtWidgets import QGroupBox, QLabel
        texts = " ".join(w.text() for w in page.findChildren(QLabel))
        for gone in ("Privacy and access", "AI tutor for each subject", "Export student data", "Wellbeing",
                     "Revision planner", "Using real student data"):
            assert gone not in texts, gone
        cardw.server.setText(server["url"])
        cardw.key.setText(server["admin_key"])
        cardw._save()
        assert settings.data["premium"]["server"] == server["url"]
        assert cardw.key.text() == ""                       # never left on screen
        assert server["admin_key"] not in (paths.root / "premium_admin.json").read_text(encoding="utf-8")
        cardw._test()
        assert said[-1][0] == "info" and "admin key works" in said[-1][1]

        # Levels and prices: give every level a model.
        def fake_exec(dlg):
            dlg._suggest()
            if os.environ.get("CAMJR_SHOTS"):
                dlg.grab().save(os.path.join(os.environ["CAMJR_SHOTS"], "premium_levels.png"))
            return QDialog.Accepted
        monkeypatch.setattr(premium_ui.LevelsDialog, "exec", fake_exec)
        cardw._levels()
        assert "Saved" in said[-1][1]
        saved = premium_ui._client(win.ctx).settings()["levels"]
        assert [lv["id"] for lv in saved] == ["lite", "standard", "premium"]
        assert saved[2]["models"]["ENG"] == "anthropic/claude-opus-5.5"
        cardw._test()
        assert "Premium: Mathematics, English, Science" in said[-1][1]
        assert "× 2.5" in cardw.summary.text() and "9 of 9" in cardw.summary.text()

        # A learner computer connects; the owner adds ₹25 to it.
        learner, h, pt, acc = _family(server, tmp_path, "mary-pc")
        d = premium_ui.AccountsDialog(page, premium_ui._client(win.ctx))
        row = next(r for r in range(d.table.rowCount()) if d.table.item(r, 0).text() == acc)
        d.table.selectRow(row)
        monkeypatch.setattr(QInputDialog, "getDouble", staticmethod(lambda *a, **k: (25.0, True)))
        monkeypatch.setattr(QInputDialog, "getText", staticmethod(lambda *a, **k: ("Paid in cash", True)))
        d._credit()
        assert "₹135.00" in said[-1][1]               # ₹100 starter + ₹10 consent payment + ₹25 from the owner
        assert "computers" in d.summary.text()
        if os.environ.get("CAMJR_SHOTS"):
            page.premium_card.frame.grab().save(os.path.join(os.environ["CAMJR_SHOTS"], "premium_card.png"))
            d.resize(1000, 420)
            d.grab().save(os.path.join(os.environ["CAMJR_SHOTS"], "premium_accounts.png"))
        d.deleteLater()
    finally:
        win.shutdown()
        faulthandler.cancel_dump_traceback_later()
        db.close()


def test_learner_settings_card_connects_and_shows_the_levels(server, tmp_path, monkeypatch):
    """CamJr (Mary): Settings > Premium tutor connects the computer and shows the balance and levels."""
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    import faulthandler
    from app import edition
    from app.config import Paths, Settings
    from app.core import content
    from app.db.connection import Database
    from app.premium import client as client_mod
    from app.ui.main_window import MainWindow
    from app.ui.widgets import AppContext
    monkeypatch.setattr(edition, "EDITION", "student")
    adm = _admin(server, tmp_path)
    s = _models(adm.settings())
    s["levels"][0]["models"]["ENG"] = ""
    adm.save_settings(s)
    real = client_mod.PremiumClient
    monkeypatch.setattr(client_mod, "PremiumClient",
                        lambda srv, f, v="", **k: real(srv, f, v, hashes=_hashes("mary-card")))
    paths = Paths(tmp_path / "mary")
    paths.ensure()
    settings = Settings(paths.settings)
    settings.set("wellbeing", {"enabled": False})
    settings.set("updates", {"auto_check": False})
    content.set_role(settings, "student")
    settings.data["premium"] = {"server": server["url"]}
    db = Database(paths)
    db.open()
    win = MainWindow(AppContext(paths, settings, db))
    try:
        page = win.pages["settings"]
        page.refresh()
        assert page.premium_card is None                    # no admin card on a learner's app
        cardw = page.learner_premium_card
        assert cardw is not None and not cardw.frame.isHidden()
        assert "not linked" in cardw.state.text()
        assert cardw.check() is None and "Account..." in cardw.state.text()        # nothing to read until a parent links it
        _family(server, tmp_path, "mary-card", child="Mary", state_file=paths.root / "premium.json")
        page.refresh()
        assert "Linked to <b>Mary</b>" in cardw.state.text()
        a = cardw.check()
        assert a is not None and a.balance_paise == 11000 and a.student == "Mary"
        assert "₹110.00" in cardw.state.text() and "Premium tutor is on" in cardw.state.text()
        text = cardw.levels.text()
        assert "<b>Lite</b>: Mathematics, Science" in text
        assert "<b>Premium</b>: Mathematics, English, Science" in text
        page.refresh()
        assert "Mary" in cardw.state.text()
        if os.environ.get("CAMJR_SHOTS"):
            cardw.check()
            cardw.frame.grab().save(os.path.join(os.environ["CAMJR_SHOTS"], "premium_learner_card.png"))
    finally:
        win.shutdown()
        faulthandler.cancel_dump_traceback_later()
        db.close()
        adm.save_settings(_models(s))



def _pay(server, link_id):
    import urllib.request
    urllib.request.urlopen(urllib.request.Request(f"{server['fake']}/control/pay/{link_id}", method="POST"), timeout=10).read()


def test_learner_tops_up_with_upi_and_the_credit_is_added_once(server, tmp_path):
    adm = _admin(server, tmp_path)
    st = adm.settings()
    c, h, pt, kid = _family(server, tmp_path, "topup-pc")
    start = h.balance_paise
    assert c.account().topup.enabled is False
    with pytest.raises(PremiumError) as e:
        c.start_topup(10000)
    assert e.value.code == "topup_off"
    adm.save_settings({**st, "topup_enabled": True})
    try:
        a = c.account()
        assert a.topup.enabled and a.topup.amounts_paise == (10000, 20000, 50000)
        link = c.start_topup(20000)
        assert link["url"].startswith("https://rzp.io/")
        assert c.topup_status(link["id"])["status"] == "created"
        _pay(server, link["id"])
        done = c.topup_status(link["id"])
        assert done["status"] == "paid" and done["balance_paise"] == start + 20000
        assert c.topup_status(link["id"])["balance_paise"] == start + 20000     # asking again adds nothing
        tops = adm.topups()
        assert tops["enabled"] and any(t["id"] == link["id"] and t["status"] == "paid" for t in tops["topups"])
        rows = adm.ledger(a.account)
        # The parent's ₹10 consent payment and this one top-up - each added exactly once.
        assert [r["kind"] for r in rows].count("topup") == 2
        assert sorted(r["reason"].split(" pay_")[0] for r in rows if r["kind"] == "topup") == ["Parent consent payment", "UPI top-up"]
        # Paused accounts cannot top up.
        adm.block(a.account, True, "test")
        assert c.account().blocked
        with pytest.raises(PremiumError) as e:
            c.start_topup(10000)
        assert e.value.code == "blocked"
        adm.block(a.account, False)
    finally:
        adm.save_settings(st)


def test_learner_topup_window_shows_a_qr_and_notices_the_payment(server, tmp_path, monkeypatch):
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from app.ui import premium_learner_ui as ui
    adm = _admin(server, tmp_path)
    st = adm.settings()
    adm.save_settings({**st, "topup_enabled": True, "topup_amounts_paise": [10000, 25000]})
    try:
        c, *_ = _family(server, tmp_path, "topup-win")
        acc = c.account()
        d = ui.TopupDialog(None, c, acc)
        opened = []
        monkeypatch.setattr(ui.QDesktopServices, "openUrl", lambda u: opened.append(u.toString()))
        d.start(25000)
        assert d.qr.pixmap() is not None and not d.qr.pixmap().isNull()
        assert "₹250.00" in d.howto.text() and "Waiting" in d.status.text()
        d.open_page()
        assert opened == [d.link["url"]]
        _pay(server, d.link["id"])
        import time
        for _ in range(100):
            d._tick()
            app.processEvents()
            if "Paid" in d.status.text():
                break
            time.sleep(0.05)
        assert "Paid" in d.status.text() and rupees(acc.balance_paise + 25000) in d.status.text()
        if os.environ.get("CAMJR_SHOTS"):
            d.grab().save(os.path.join(os.environ["CAMJR_SHOTS"], "premium_topup.png"))
        d.done(0)
    finally:
        adm.save_settings(st)


def test_studio_money_and_learner_dialogs(server, tmp_path, monkeypatch):
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication, QInputDialog
    QApplication.instance() or QApplication([])
    from app.ui import premium_ui
    monkeypatch.setattr(premium_ui, "info", lambda *a: None)
    monkeypatch.setattr(premium_ui, "warn", lambda *a: (_ for _ in ()).throw(AssertionError(a[-1])))
    adm = _admin(server, tmp_path)
    adm.save_settings(_models(adm.settings()))
    learner, h, pt, acc = _family(server, tmp_path, "money-pc")
    learner.send("lite", "MATH", [{"role": "user", "content": "What is 2+2?"}])
    m = premium_ui.MoneyDialog(None, adm)
    assert m.or_table.rowCount() == 3
    assert m.or_table.item(1, 1).text() == "$0.4000"                     # OpenRouter's own figure for the month
    assert "credit left" in m.or_head.text() and "runs out around" in m.or_head.text()
    assert m.months_table.rowCount() == 6 and m.month.count() == 6
    assert any(m.acc_table.item(r, 0).text() == acc for r in range(m.acc_table.rowCount()))
    m.month.setCurrentIndex(1)                                            # an earlier month: nobody yet
    assert m.acc_table.rowCount() == 0
    if os.environ.get("CAMJR_SHOTS"):
        m.month.setCurrentIndex(0)
        m.grab().save(os.path.join(os.environ["CAMJR_SHOTS"], "premium_money.png"))
    m.deleteLater()
    d = premium_ui.AccountsDialog(None, adm)
    d.find.setText(acc)
    assert d.table.rowCount() == 1 and d.table.item(0, 2).text() == "Active"
    d.table.selectRow(0)
    monkeypatch.setattr(QInputDialog, "getText", staticmethod(lambda *a, **k: ("unpaid", True)))
    d._pause()
    d.find.setText(acc)
    d.table.selectRow(0)
    assert d.table.item(0, 2).text() == "Paused"
    with pytest.raises(PremiumError):
        learner.send("lite", "MATH", [{"role": "user", "content": "hi"}])
    d._pause()
    d.find.setText(acc)
    assert d.table.item(0, 2).text() == "Active"
    shown = []
    monkeypatch.setattr(premium_ui.HistoryDialog, "exec", lambda self: shown.append(self.windowTitle()))
    d.table.selectRow(0)
    d._history()
    assert shown and acc in shown[0]
    d.deleteLater()


# ---------------------------------------------------------------- item G: the parent's window (0.17.0)
def _qt():
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def _spin(app, dlg, until, rounds=200):
    import time
    for _ in range(rounds):
        dlg._tick()
        app.processEvents()
        if until():
            return True
        time.sleep(0.03)
    return False


def _gate_setup(server, tmp_path, monkeypatch, name):
    """An AccountDialog on a 'computer' called name, with the browser and the message boxes played by the test."""
    from types import SimpleNamespace

    from app.config import Paths, Settings
    from app.ui import account_ui as ui
    paths = Paths(tmp_path / name)
    paths.ensure()
    settings = Settings(paths.settings)
    settings.data["premium"] = {"server": server["url"]}
    ctx = SimpleNamespace(settings=settings, paths=paths)
    client = PremiumClient(server["url"], paths.root / "premium.json", "0.17.0", hashes=_hashes(name))
    monkeypatch.setattr(ui, "client_for", lambda c: client)
    opened, said = [], []
    monkeypatch.setattr(ui.QDesktopServices, "openUrl", lambda u: opened.append(u.toString()))
    monkeypatch.setattr(ui, "info", lambda p, t, m: said.append(("info", m)))
    monkeypatch.setattr(ui, "warn", lambda p, t, m: said.append(("warn", m)))
    answers = {"ask": True}
    monkeypatch.setattr(ui, "ask", lambda *a, **k: answers["ask"])
    return ui, ctx, client, opened, said, answers


def test_the_gate_walks_a_parent_from_sign_in_to_a_linked_computer(server, tmp_path, monkeypatch):
    app = _qt()
    from PySide6.QtWidgets import QDialog
    ui, ctx, client, opened, said, answers = _gate_setup(server, tmp_path, monkeypatch, "gate-pc")
    dlg = ui.AccountDialog(None, ctx, gate=True)
    assert dlg.stack.currentWidget() is dlg.p_sign
    assert "Google account" in dlg.sign_intro.text()
    dlg.start_sign_in()
    assert opened and opened[-1] == dlg.signin.url
    assert _browser(dlg.signin, "mum.gate@example.com")                   # the parent finishes in the browser
    assert _spin(app, dlg, lambda: dlg.ptoken is not None)
    assert dlg.stack.currentWidget() is dlg.p_kids and "mum.gate@example.com" in dlg.kids_head.text()
    # Add the child: the notice is shown and the button waits for the tick.
    dlg.show_add()
    dlg.name_edit.setText("Tara")
    dlg.add_child()
    assert dlg.stack.currentWidget() is dlg.p_consent
    assert dlg.agree_btn.text() == "Agree and pay ₹10.00" and not dlg.agree_btn.isEnabled()
    shown = " ".join(w.text() for w in dlg.p_consent.findChildren(__import__("PySide6.QtWidgets", fromlist=["QLabel"]).QLabel))
    assert "For Tara." in shown and "not stored on our server" in shown and "privacy@edtonic.com" in shown
    dlg.agree_box.setChecked(True)
    assert dlg.agree_btn.isEnabled()
    dlg.agree()
    assert dlg.stack.currentWidget() is dlg.p_pay and "₹10.00" in dlg.pay_how.text()
    assert dlg.qr.pixmap() is not None and not dlg.qr.pixmap().isNull()
    dlg._open_pay()
    assert opened[-1] == dlg.pay["url"]
    _pay(server, dlg.pay["id"])
    assert _spin(app, dlg, lambda: "Paid" in dlg.pay_status.text())
    dlg.load_kids()
    kid = dlg.me["students"][0]
    assert kid["consent"] == "active" and kid["balance_paise"] == 11000 and not client.is_linked()
    # Link this computer: the gate closes and the app is linked.
    dlg.link_here(kid)
    assert dlg.result() == QDialog.Accepted and client.is_linked() and client.student_name() == "Tara"
    assert any("now linked to Tara" in m for _, m in said)
    dlg.deleteLater()

    # Settings > Account on the same computer: the child is shown as linked here; removing this computer locks it.
    mng = ui.AccountDialog(None, ctx, gate=False)
    mng.start_sign_in()
    _browser(mng.signin, "mum.gate@example.com")
    assert _spin(app, mng, lambda: mng.ptoken is not None)
    texts = " ".join(w.text() for w in mng.p_kids.findChildren(__import__("PySide6.QtWidgets", fromlist=["QLabel"]).QLabel))
    assert "This computer is linked to Tara" in texts
    kid = mng.me["students"][0]
    mng.unlink(kid, kid["computers"][0])
    assert not client.is_linked() and mng.result() == QDialog.Accepted
    assert any("no longer linked" in m for _, m in said)
    mng.deleteLater()


def test_gate_quit_and_the_withdraw_button(server, tmp_path, monkeypatch):
    app = _qt()
    from PySide6.QtWidgets import QDialog
    ui, ctx, client, opened, said, answers = _gate_setup(server, tmp_path, monkeypatch, "gate-pc2")
    dlg = ui.AccountDialog(None, ctx, gate=True)
    answers["ask"] = False
    dlg.reject()                                              # "Stay"
    assert not dlg.quit_requested                              # "Stay" keeps the gate
    answers["ask"] = True
    dlg.reject()
    assert dlg.quit_requested
    dlg.deleteLater()
    # A parent takes consent back from Settings > Account: the child is deleted and this computer locks.
    c, h, pt, kid = _family(server, tmp_path, "gate-pc2", child="Ravi", email="dad.gate@example.com",
                            state_file=ctx.paths.root / "premium.json")
    assert client.is_linked()
    mng = ui.AccountDialog(None, ctx, gate=False)
    mng.start_sign_in()
    _browser(mng.signin, "dad.gate@example.com")
    assert _spin(app, mng, lambda: mng.ptoken is not None)
    mng.withdraw(mng.me["students"][0])
    assert not client.is_linked() and mng.result() == QDialog.Accepted
    assert _admin(server, tmp_path).accounts()   # the account row and its ledger stay
    row = next(a for a in _admin(server, tmp_path).accounts() if a["id"] == kid)
    assert row["consent"] == "withdrawn" and row["computers"] == 0
    mng.deleteLater()


def test_start_up_check_locks_the_app_until_a_parent_links_it(server, tmp_path, monkeypatch):
    app = _qt()
    import time

    from PySide6.QtWidgets import QWidget
    ui, ctx, client, opened, said, answers = _gate_setup(server, tmp_path, monkeypatch, "boot-pc")
    gates = []
    monkeypatch.setattr(ui, "open_gate", lambda win, c: gates.append(win))
    monkeypatch.setenv("CAMJR_REQUIRE_ACCOUNT", "1")
    win = QWidget()
    # Not linked and no parent yet: the gate opens.
    ui.ensure_linked(win, ctx)
    assert gates == [win]
    # Linked: nothing opens, even while the server is asked quietly.
    _family(server, tmp_path, "boot-pc", email="boot@example.com", state_file=ctx.paths.root / "premium.json")
    win2 = QWidget()
    ui.ensure_linked(win2, ctx)
    for _ in range(40):
        app.processEvents()
        time.sleep(0.02)
    assert gates == [win]
    # A parent removes the computer: the quiet check at the next start opens the gate.
    pt = _parent_token(server, "boot@example.com", client)
    kid = client.parent_me(pt)["students"][0]
    client.parent_unlink(pt, kid["computers"][0]["id"])
    assert client.is_linked()                                  # this computer does not know yet
    win3 = QWidget()
    ui.ensure_linked(win3, ctx)
    for _ in range(100):
        app.processEvents()
        time.sleep(0.02)
        if win3 in gates:
            break
    assert win3 in gates and not client.is_linked()
    # The gate is off in the Studio and in packaged build checks.
    monkeypatch.delenv("CAMJR_REQUIRE_ACCOUNT")
    assert not ui.gate_enabled()
    monkeypatch.setenv("CAMJR_REQUIRE_ACCOUNT", "1")
    monkeypatch.setenv("CAMJR_SELFTEST_WEB", "x")
    assert not ui.gate_enabled()


def test_parent_flow_rules_through_the_client(server, tmp_path):
    adm = _admin(server, tmp_path)
    c, h, pt, kid = _family(server, tmp_path, "rules-pc", child="Kai", email="rules@example.com", adm=adm)
    me = c.parent_me(pt)
    assert me["students"][0]["computers"][0]["label"] == "rules-pc" and me["max_computers"] == 3
    # A second child, and a third computer for Kai, need no new consent for the computers but each child needs their own.
    kid2 = c.parent_add_child(pt, "Mia", 2013)["students"][1]["account"]
    with pytest.raises(PremiumError) as e:
        c.parent_link(pt, kid2, "x")
    assert e.value.code == "consent_needed"
    with pytest.raises(PremiumError) as e:
        c.parent_consent(pt, kid2, "an-old-notice")
    assert e.value.code == "not_agreed"
    # A parent token that was changed, or has run out, is refused with a code the window understands.
    with pytest.raises(PremiumError) as e:
        c.parent_me(pt[:-2] + "xx")
    assert e.value.code == "parent_signed_out"
    # The owner's view: parent, child, consent, computers.
    row = next(a for a in adm.accounts() if a["id"] == kid)
    assert row["parent_email"] == "rules@example.com" and row["student_name"] == "Kai" and row["consent"] == "active"
    assert row["computers"] == 1
    assert len(adm.computers(kid)) == 1
    assert adm.unlink(kid) == 1
    with pytest.raises(PremiumError) as e:                    # removed by the owner: the next call says sign in again
        c.account()
    assert e.value.code == "needs_sign_in" and not c.is_linked()
    # The owner can switch consent on by hand for a parent who agreed but whose payment is not recorded.
    link = c.parent_consent(pt, kid2, c.notice()["version"])
    assert link["status"] == "agreed"
    adm.activate_consent(kid2)
    assert c.parent_link(pt, kid2, "again").linked and c.account().student == "Mia"
