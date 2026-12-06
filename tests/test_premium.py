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


def test_learner_gets_starter_once_and_keeps_the_account_after_a_reinstall(server, tmp_path):
    c = PremiumClient(server["url"], tmp_path / "a" / "premium.json", "0.16.0", hashes=_hashes("pc-1"))
    acc = c.hello()
    assert acc.new_account and acc.balance_paise == 10000 and acc.premium
    assert c.saved_account() == acc.account
    assert "token" in (tmp_path / "a" / "premium.json").read_text(encoding="utf-8")
    # "Reinstall": a fresh data folder on the same computer.
    again = PremiumClient(server["url"], tmp_path / "b" / "premium.json", "0.16.0", hashes=_hashes("pc-1")).hello()
    assert again.account == acc.account and not again.new_account and again.balance_paise == 10000
    other = PremiumClient(server["url"], tmp_path / "c" / "premium.json", hashes=_hashes("pc-2")).hello()
    assert other.account != acc.account


def test_admin_sets_levels_then_messages_are_charged_and_stop_at_zero(server, tmp_path):
    adm = _admin(server, tmp_path)
    assert adm.health()["ok"]
    s = _models(adm.settings())
    assert s["margin"] == 2.5                       # owner, 5 Dec 2026
    s["test_price_paise"] = 2500
    adm.save_settings(s)

    c = PremiumClient(server["url"], tmp_path / "premium.json", hashes=_hashes("pc-3"))
    acc = c.account()                               # connects by itself the first time
    assert all(lv.ready for lv in acc.levels)
    assert [lv.name for lv in acc.levels] == ["Lite", "Standard", "Premium"]
    assert all(lv.serves("MATH") and lv.serves("ENG") and lv.serves("SCI") for lv in acc.levels)
    r = c.send("standard", "MATH", [{"role": "user", "content": "What is 2 + 2?"}])
    assert "test/standard-math" in r.text and "2 + 2" in r.text
    r2 = c.send("standard", "ENG", [{"role": "user", "content": "What is a noun?"}])
    assert "test/standard-eng" in r2.text
    # fake AI cost 0.001 USD x 90 x 100 x 2.5 = 22.5 -> 23 paise
    assert r.charge_paise == 23 and r2.balance_paise == 10000 - 46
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
    c = PremiumClient(server["url"], f, hashes=_hashes("pc-4"))
    first = c.hello().account
    st = json.loads(f.read_text(encoding="utf-8"))
    import base64
    from app.core import protect
    st["token"] = base64.b64encode(protect.protect(b"S9-AAAA-AAAA.forged")).decode("ascii")
    f.write_text(json.dumps(st), encoding="utf-8")
    assert c.account().account == first


def test_pictures_only_on_levels_that_see_them(server, tmp_path):
    adm = _admin(server, tmp_path)
    adm.save_settings(_models(adm.settings()))
    c = PremiumClient(server["url"], tmp_path / "premium.json", hashes=_hashes("pc-5"))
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
    c = PremiumClient(server["url"], tmp_path / "premium.json", hashes=_hashes("pc-6"))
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
        learner = PremiumClient(server["url"], tmp_path / "mary" / "premium.json", hashes=_hashes("mary-pc"))
        acc = learner.hello().account
        d = premium_ui.AccountsDialog(page, premium_ui._client(win.ctx))
        row = next(r for r in range(d.table.rowCount()) if d.table.item(r, 0).text() == acc)
        d.table.selectRow(row)
        monkeypatch.setattr(QInputDialog, "getDouble", staticmethod(lambda *a, **k: (25.0, True)))
        monkeypatch.setattr(QInputDialog, "getText", staticmethod(lambda *a, **k: ("Paid in cash", True)))
        d._credit()
        assert "₹125.00" in said[-1][1]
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
        assert "Not connected" in cardw.state.text()
        a = cardw.check()
        assert a is not None and a.balance_paise == 10000
        assert "₹100.00" in cardw.state.text() and "Premium tutor is on" in cardw.state.text()
        text = cardw.levels.text()
        assert "<b>Lite</b>: Mathematics, Science" in text
        assert "<b>Premium</b>: Mathematics, English, Science" in text
        page.refresh()
        assert a.account in cardw.state.text()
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
    c = PremiumClient(server["url"], tmp_path / "t" / "premium.json", "0.16.8", hashes=_hashes("topup-pc"))
    start = c.hello().balance_paise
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
        assert [r["kind"] for r in rows].count("topup") == 1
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
        c = PremiumClient(server["url"], tmp_path / "w" / "premium.json", "0.16.8", hashes=_hashes("topup-win"))
        c.hello()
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
    learner = PremiumClient(server["url"], tmp_path / "m" / "premium.json", hashes=_hashes("money-pc"))
    acc = learner.hello().account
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
