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
    monkeypatch.setenv("STAGE9_DEVICE_WIN", "6B0E3B8C-2E1F-4A34-9C5D-7A1D3E9F5B21")
    monkeypatch.setenv("STAGE9_DEVICE_BOARD", "00000000-0000-0000-0000-000000000000")   # dummy -> left out
    h = device.device_hashes(refresh=True)
    assert set(h) == {"win"}
    assert len(h["win"]) == 64 and "6b0e3b8c" not in h["win"]
    assert h == device.device_hashes(refresh=True)
    assert device.hashed("win", "ABC") != device.hashed("board", "ABC")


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
    s = adm.settings()
    for lv in s["levels"]:
        lv["model"] = f"test/{lv['id']}"
    s["test_price_paise"] = 2500
    adm.save_settings(s)

    c = PremiumClient(server["url"], tmp_path / "premium.json", hashes=_hashes("pc-3"))
    acc = c.account()                               # connects by itself the first time
    assert all(lv.ready for lv in acc.levels)
    assert [lv.name for lv in acc.levels] == ["Quick", "Standard", "Best"]
    r = c.send("standard", [{"role": "user", "content": "What is 2 + 2?"}])
    assert "test/standard" in r.text and "2 + 2" in r.text
    # fake AI cost 0.001 USD x 90 x 100 x 1.5 = 13.5 -> 14 paise
    assert r.charge_paise == 14 and r.balance_paise == 10000 - 14
    # A free model's message is charged the test price, capped at the hold (Best holds ₹10).
    total = r.balance_paise
    while total > 0:
        r = c.send("best", [{"role": "user", "content": "free please"}])
        assert r.charge_paise == min(1000, total)
        total = r.balance_paise
    with pytest.raises(PremiumError) as e:
        c.send("quick", [{"role": "user", "content": "one more"}])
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
    s = adm.settings()
    for lv in s["levels"]:
        lv["model"] = f"test/{lv['id']}"
    adm.save_settings(s)
    c = PremiumClient(server["url"], tmp_path / "premium.json", hashes=_hashes("pc-5"))
    pic = [{"role": "user", "content": [{"type": "text", "text": "Look"},
                                        {"type": "image_url", "image_url": {"url": "data:image/png;base64,iVBORw0KGgo="}}]}]
    with pytest.raises(PremiumError) as e:
        c.send("quick", pic)
    assert e.value.code == "no_pictures"
    assert c.send("standard", pic).charge_paise > 0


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
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from app.ui.premium_ui import LevelsDialog
    src = {"margin": 1.5, "inr_per_usd": 90, "starter_paise": 10000, "test_price_paise": 0, "rate_per_minute": 20,
           "levels": [{"id": "quick", "name": "Quick", "model": "", "images": False, "max_tokens": 500,
                       "reserve_paise": 100, "estimate_paise": 10},
                      {"id": "best", "name": "Best", "model": "x/y", "images": True, "max_tokens": 1500,
                       "reserve_paise": 1000, "estimate_paise": 100}]}
    d = LevelsDialog(None, src)
    d.table.item(0, 1).setText("openai/gpt-4o-mini")
    d.test.setValue(0.5)
    out = d.result_settings()
    assert out["levels"][0]["model"] == "openai/gpt-4o-mini"
    assert out["levels"][1]["images"] is True and out["levels"][1]["reserve_paise"] == 1000
    assert out["test_price_paise"] == 50 and out["starter_paise"] == 10000
    d.table.item(0, 3).setText("lots")
    with pytest.raises(ValueError):
        d.result_settings()
    d.deleteLater()
    app.processEvents()


def test_studio_settings_card_connects_and_adds_credit(server, tmp_path, monkeypatch):
    """Kagay Jr Studio: Settings > Premium credits - save address and key, test, set levels, add credit."""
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
            for r in range(dlg.table.rowCount()):
                dlg.table.item(r, 1).setText(f"test/{dlg.table.item(r, 0).data(0x0100)}")
            return QDialog.Accepted
        monkeypatch.setattr(premium_ui.LevelsDialog, "exec", fake_exec)
        cardw._levels()
        assert "Saved" in said[-1][1]
        assert all(lv["model"] for lv in premium_ui._client(win.ctx).settings()["levels"])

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
        if os.environ.get("S9_SHOTS"):
            page.premium_card.frame.grab().save(os.path.join(os.environ["S9_SHOTS"], "premium_card.png"))
            d.resize(1000, 420)
            d.grab().save(os.path.join(os.environ["S9_SHOTS"], "premium_accounts.png"))
        d.deleteLater()
    finally:
        win.shutdown()
        faulthandler.cancel_dump_traceback_later()
        db.close()
