"""0.2.2: in-app updates from GitHub Releases."""
import importlib.util
import json
from datetime import datetime, timedelta
from pathlib import Path

from app.config import APP_VERSION, Paths, Settings
from app.core import updater

ROOT = Path(__file__).resolve().parents[1]


def _asset(name):
    return {"name": name, "browser_download_url": "https://example.invalid/" + name, "size": 1234}


def test_version_compare():
    assert updater.is_newer("0.2.3", "0.2.2")
    assert updater.is_newer("v1.0", "0.9.9")
    assert updater.is_newer("0.10.0", "0.9.0")
    assert not updater.is_newer("0.2.2", "0.2.2")
    assert not updater.is_newer("0.2.1", "0.2.2")
    assert not updater.is_newer("nonsense", "0.2.2")


def test_release_needs_installer_and_checksum():
    exe = "Stage9Tutor-Setup-0.3.0.exe"
    base = {"tag_name": "v0.3.0", "body": "notes", "html_url": "u"}
    assert updater.parse_release({**base, "assets": [_asset(exe)]}) is None
    rel = updater.parse_release({**base, "assets": [_asset(exe), _asset(exe + ".sha256")]})
    assert rel.version == "0.3.0" and rel.installer_name == exe and rel.notes == "notes"
    assert updater.parse_release({**base, "draft": True, "assets": [_asset(exe), _asset(exe + ".sha256")]}) is None
    assert updater.parse_release({**base, "prerelease": True,
                                  "assets": [_asset(exe), _asset(exe + ".sha256")]}) is None
    # Installers of other apps are never picked up.
    assert updater.parse_release({**base, "assets": [_asset("Other-Setup-9.exe"),
                                                     _asset("Other-Setup-9.exe.sha256")]}) is None


def test_check_schedule(tmp_path):
    paths = Paths(tmp_path)
    paths.ensure()
    s = Settings(paths.settings)
    assert updater.check_due(s)
    updater.record_check(s)
    assert not updater.check_due(s)
    u = dict(s.get("updates"))
    u["last_check"] = (datetime.now() - timedelta(hours=21)).isoformat()
    s.set("updates", u)
    assert updater.check_due(s)
    u["auto_check"] = False
    s.set("updates", u)
    assert not updater.check_due(s)


def test_old_settings_file_gets_update_defaults(tmp_path):
    """A settings.json written by 0.1.0/0.2.1 has no 'updates' section."""
    paths = Paths(tmp_path)
    paths.ensure()
    paths.settings.write_text(json.dumps({"display_name": "A", "font_size": 13}), encoding="utf-8")
    s = Settings(paths.settings)
    assert s.get("display_name") == "A" and s.get("updates")["auto_check"] is True


def test_download_verifies_checksum(tmp_path, monkeypatch):
    payload = b"installer bytes"
    import hashlib
    good = hashlib.sha256(payload).hexdigest()

    class Resp:
        def __init__(self, data):
            self.data, self.headers = data, {"Content-Length": str(len(data))}

        def read(self, n=-1):
            out, self.data = (self.data, b"") if n < 0 else (self.data[:n], self.data[n:])
            return out

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    rel = updater.Release("9.9.9", "", "", "Stage9Tutor-Setup-9.9.9.exe", "https://x/exe", len(payload), "https://x/sha")
    monkeypatch.setattr(updater.tempfile, "gettempdir", lambda: str(tmp_path))
    for checksum, ok in ((good, True), ("0" * 64, False)):
        monkeypatch.setattr(updater, "_get", lambda url, timeout=20, c=checksum: (c + "  file").encode())
        monkeypatch.setattr(updater.urllib.request, "urlopen", lambda req, timeout=60: Resp(payload))
        if ok:
            assert updater.download(rel).read_bytes() == payload
        else:
            try:
                updater.download(rel)
                raise AssertionError("bad checksum accepted")
            except ValueError:
                pass
            assert not list(Path(tmp_path, "Stage9Tutor-update").glob("*.part"))


def test_installer_is_silent_and_per_user():
    cmd = updater.installer_command(Path("C:/t/Stage9Tutor-Setup-9.9.9.exe"))
    assert "/SILENT" in cmd and "/CURRENTUSER" in cmd and "/CLOSEAPPLICATIONS" in cmd


def test_version_numbers_match_everywhere():
    spec = importlib.util.spec_from_file_location("release_tool", ROOT / "tools" / "release.py")
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    assert tool.problems() == [], tool.problems()
    assert set(tool.versions().values()) == {APP_VERSION}


def test_installer_keeps_app_identity():
    iss = (ROOT / "packaging" / "installer.iss").read_text(encoding="utf-8")
    # v0.11.0: Stage 9 Tutor (the default edition) keeps the AppId and folder every installed computer has;
    # Stage 9 Studio has its own.
    start = iss.index('#if Edition == "studio"')
    other = iss.index("#else", start)
    studio, tutor = iss[start:other], iss[other:iss.index("#endif", other)]
    assert '#define AppGuid "{{6B0E3B8C-2E1F-4A34-9C5D-7A1D3E9F5B21}"' in tutor
    assert '#define AppName "Stage 9 Tutor"' in tutor and '#define AppKey "Stage9Tutor"' in tutor
    assert "6B0E3B8C" not in studio and '#define AppName "Stage 9 Studio"' in studio
    assert "AppId={#AppGuid}" in iss
    assert r"DefaultDirName={localappdata}\Programs\{#AppName}" in iss
    assert '#define Edition "student"' in iss
    assert "Check: WizardSilent" in iss          # reopens the app after an in-app update
