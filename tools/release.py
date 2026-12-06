"""Release helpers.

  python tools/release.py check      # the version number matches in every place it appears
  python tools/release.py version    # print the app version
  python tools/release.py notes      # release notes (WHATS_NEW entry) as Markdown
"""
from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _config() -> dict:
    tree = ast.parse((ROOT / "app" / "config.py").read_text(encoding="utf-8"))
    out = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name) and \
                node.targets[0].id in ("APP_VERSION", "WHATS_NEW"):
            out[node.targets[0].id] = ast.literal_eval(node.value)
    return out


def versions() -> dict[str, str]:
    cfg = _config()
    iss = (ROOT / "packaging" / "installer.iss").read_text(encoding="utf-8")
    vi = (ROOT / "packaging" / "version_info.txt").read_text(encoding="utf-8")
    filevers = re.search(r"filevers=\((\d+), (\d+), (\d+), \d+\)", vi)
    return {
        "app/config.py APP_VERSION": cfg["APP_VERSION"],
        "packaging/installer.iss AppVersion": re.search(r'#define AppVersion "([^"]+)"', iss).group(1),
        "packaging/version_info.txt FileVersion": re.search(r"'FileVersion', '([^']+)'", vi).group(1),
        "packaging/version_info.txt filevers": ".".join(filevers.groups()),
    }


def problems() -> list[str]:
    v = versions()
    cfg = _config()
    out = []
    if len(set(v.values())) != 1:
        out.append("Version numbers differ: " + ", ".join(f"{k}={x}" for k, x in v.items()))
    if cfg["APP_VERSION"] not in cfg["WHATS_NEW"]:
        out.append(f"WHATS_NEW in app/config.py has no entry for {cfg['APP_VERSION']}")
    return out


def notes() -> str:
    cfg = _config()
    items = cfg["WHATS_NEW"].get(cfg["APP_VERSION"], [])
    lines = ["### What's new", ""] + [f"- {i}" for i in items] + [
        "", "Your learning records, repositories, sessions and settings are kept. The app backs up your data "
        "before installing and again before any database change.",
        "", "**Installing:** each app offers this update by itself (or use *Settings > About this version > Check for "
        "updates now*). To install by hand, run the right installer below - no need to uninstall first:",
        "", "- `CamJr-Setup-" + cfg["APP_VERSION"] + ".exe` - **CamJr**, for learners' computers",
        "- `CamJrStudio-Setup-" + cfg["APP_VERSION"] + ".exe` - **CamJr Studio**, for the Studio computer only",
        "", "The `Stage9Tutor-Setup-...` and `Stage9Studio-Setup-...` files are the same two installers under their old "
        "names, so computers that still have the old app can update by themselves. You do not need them."]
    return "\n".join(lines)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    cmd = sys.argv[1] if len(sys.argv) > 1 else "check"
    if cmd == "version":
        print(_config()["APP_VERSION"])
    elif cmd == "notes":
        print(notes())
    else:
        p = problems()
        print("\n".join(p) if p else f"OK: version {_config()['APP_VERSION']} everywhere")
        sys.exit(1 if p else 0)
