"""Library > Repository > Import a folder... and Find missing files... (v0.15.4, Studio)."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QFileDialog, QProgressDialog

from app.core import batch, content, folder_import
from app.ui.widgets import ask, background_extractor, info, run_responsive, show_error


def _start_dir(ctx) -> str:
    folder = content.config(ctx.settings).get("folder")
    for p in [Path(folder).parent if folder else None, Path("G:/My Drive"), Path.home() / "Google Drive",
              Path.home()]:
        if p and p.exists():
            return str(p)
    return str(Path.home())


def run(page, ctx, restore_only: bool = False, folder: str | None = None) -> bool:
    title = "Find missing files" if restore_only else "Import a folder"
    if folder is None:
        folder = QFileDialog.getExistingDirectory(
            page, "Choose the folder with your PDFs (subfolders are included)" if not restore_only else
            "Choose a folder where the missing PDFs may be (subfolders are included)", _start_dir(ctx))
        if not folder:
            return False
    try:
        found, bad = run_responsive(folder_import.scan, folder, parent=page, with_progress=True,
                                    busy_text="Reading the folder...")
        pl = folder_import.plan(ctx.db, ctx.paths, folder, found, bad)
    except Exception as exc:  # noqa: BLE001
        show_error(page, "The folder could not be read. Nothing was changed.", exc)
        return False
    n_new = 0 if restore_only else len(pl.imports)
    lines = [f"{len(found)} PDF(s) found in {folder} and its subfolders."]
    if pl.restore:
        lines.append(f"- {len(pl.restore)} missing original(s) will be put back on their cards.")
    if n_new:
        lines.append(f"- {n_new} new file(s) will be imported.")
    elif not restore_only:
        lines.append("- No new files to import.")
    if pl.skipped:
        lines.append(f"- {len(pl.skipped)} already in the library - skipped.")
    if pl.twins:
        lines.append(f"- {len(pl.twins)} appear twice in the folder - used once.")
    if restore_only and pl.imports:
        lines.append(f"- {len(pl.imports)} are not in the library (use Import a folder to add them).")
    if pl.unreadable:
        lines.append(f"- {len(pl.unreadable)} could not be read (for example a Drive file that would not download).")
    if not pl.restore and not n_new:
        if pl.still_missing:
            lines.append(f"\n{len(pl.still_missing)} card(s) still have no file on this computer, e.g. "
                         + ", ".join(pl.still_missing[:5]) + ". Try another folder.")
        info(page, title, "\n".join(lines) + "\n\nNothing to do.")
        return False
    if not ask(page, title, "\n".join(lines) + "\n\nGo ahead?", "Go ahead"):
        return False
    restored = 0
    try:
        restored = folder_import.restore(ctx.db, ctx.paths, pl, ctx.settings.get("display_name") or "")
    except Exception as exc:  # noqa: BLE001
        show_error(page, "Putting files back stopped part-way. Files already put back stay.", exc)
    results = []
    if n_new:
        items = folder_import.import_list(pl)
        prog = QProgressDialog("Importing...", None, 0, len(items), page)
        prog.setWindowTitle("Importing files")
        prog.setWindowModality(Qt.ApplicationModal)
        prog.setMinimumDuration(0)

        def step(i, n, name):
            prog.setLabelText(f"Importing {i} of {n}: {name}")
            prog.setValue(i - 1)
            QGuiApplication.processEvents()
        results = batch.import_many(ctx.db, ctx.paths, ctx.settings, items, step,
                                    extractor=background_extractor(prog))
        prog.setValue(len(items))
    ctx.notify("repository")
    ok = [r for r in results if r["outcome"] != "failed"]
    failed = [r for r in results if r["outcome"] == "failed"]
    msg = []
    if restored:
        msg.append(f"{restored} missing original(s) put back - their AI step can attach the pages now.")
    if n_new:
        msg.append(f"{len(ok)} file(s) imported. Each card's AI button is ready.")
    if failed:
        msg.append(f"{len(failed)} could not be imported:\n" + "\n".join(f"- {r['file']}: {r['detail']}"
                                                                        for r in failed[:10]))
    left = [t for t in pl.still_missing]
    if left:
        msg.append(f"{len(left)} card(s) still have no file on this computer, e.g. " + ", ".join(left[:5]) + ".")
    info(page, title, "\n\n".join(msg) or "Done.")
    return bool(restored or ok)
