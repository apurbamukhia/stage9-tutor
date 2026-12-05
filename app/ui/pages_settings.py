"""Settings and data management."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QLineEdit,
                               QListWidget, QRadioButton, QSpinBox, QVBoxLayout)

from app.config import APP_NAME, APP_VERSION, PROVIDERS, SUBJECTS, set_data_dir
from app.core import backup, curriculum, export, planner, repository
from app.db.connection import integrity_check, now_iso
from app.ui.widgets import (AppContext, Page, Table, ask, banner, button, card, hrow, info, label, show_error, warn)

PRIVACY = (
    "<b>Privacy and access - please read.</b><br>"
    "&bull; Everything is stored on this computer, in the data folder shown below, and the app makes no AI API calls. "
    "Nothing is synchronised or sent anywhere - except that, if you turn on <i>Shared content</i>, books, questions, mark "
    "schemes and the curriculum (never learning records) are written to or read from the master folder you choose.<br>"
    "&bull; There are no separate logins. Anyone who can use this Windows account can open the app and see or change the "
    "same student records, including the parent/teacher view.<br>"
    "&bull; The database files and backups are <b>not encrypted</b>. Windows account protection is not encryption. Turning on "
    "Windows device encryption (BitLocker / Device encryption) is recommended, and backups should be kept somewhere private.<br>"
    "&bull; Anything you copy into ChatGPT, Claude or Gemini is then covered by that provider's terms, age rules and privacy "
    "settings. Prompts include only learning evidence for the chosen objective - no full name, school or other personal details. "
    "Check each provider's settings (for example, whether chats are used for training) with a parent or guardian.<br>"
    "&bull; Logs stay on this computer and may contain file paths; they are only shared if you export them yourself.")


class SettingsPage(Page):
    def __init__(self, ctx: AppContext):
        super().__init__(ctx, "Settings", f"{APP_NAME} {APP_VERSION}")
        s = ctx.settings
        from app import edition
        # 5 Dec 2026 (owner): Kagay Jr Studio is for content only, so its Settings leave out the privacy notice and
        # everything about a learner (copy-paste tutor per subject, demo/real student data, exporting or deleting
        # student data, wellbeing, revision planner). Kagay Jr keeps them all.
        self.lean = edition.is_studio()
        if not self.lean:
            self.body.addWidget(banner(PRIVACY, "info"))

        # About / version identification
        f, lay = card("About this version")
        self.about = label("")
        lay.addWidget(self.about)
        self.auto_update = QCheckBox("Check for updates automatically (once a day, needs internet)")
        self.auto_update.setChecked(bool((s.get("updates") or {}).get("auto_check", True)))
        self.auto_update.toggled.connect(self._save_update_cfg)
        self.update_status = label("")
        lay.addLayout(hrow(button("Check for updates now", "Primary", self._check_updates), self.auto_update, None))
        lay.addWidget(self.update_status)
        self.body.addWidget(f)

        # Profile & display
        f, lay = card("Profile and display")
        form = QFormLayout()
        self.name = QLineEdit(s.get("display_name") or "")
        self.name.setPlaceholderText("Display name only - no full legal name needed")
        self.font = QSpinBox()
        self.font.setRange(8, 22)
        self.font.setValue(int(s.get("font_size", 11)))
        self.hc = QCheckBox("High-contrast display")
        self.hc.setChecked(bool(s.get("high_contrast")))
        self.datefmt = QComboBox()
        for label_, fmt in (("03 Nov 2026", "%d %b %Y"), ("03/11/2026", "%d/%m/%Y"), ("11/03/2026", "%m/%d/%Y"),
                            ("2026-11-03", "%Y-%m-%d")):
            self.datefmt.addItem(label_, fmt)
        self.datefmt.setCurrentIndex(max(0, self.datefmt.findData(s.get("date_format"))))
        form.addRow("Display name", self.name)
        form.addRow("Text size (pt)", self.font)
        form.addRow("", self.hc)
        self.classic = QCheckBox("Classic layout (the pre-0.8 screens; takes effect after a restart)")
        self.classic.setChecked(bool(s.get("classic_ui")))
        form.addRow("", self.classic)
        form.addRow("Date format", self.datefmt)
        lay.addLayout(form)
        lay.addLayout(hrow(None, button("Apply", "Primary", self._apply_display)))
        self.body.addWidget(f)

        # Providers
        self.prov = {}
        if not self.lean:
            self._providers_card(s)
        self._rest_of_page(ctx, s)

    def _providers_card(self, s):
        f, lay = card("AI tutor for each subject")
        lay.addWidget(label("Starting assignments follow your design (Claude for English, ChatGPT for Mathematics, Gemini for "
                            "Science). They are hypotheses to test, not proven rankings. Each provider has its own prompt and "
                            "report format, so a report must go back into a session made for the same provider.", "Muted"))
        form = QFormLayout()
        for code, name, _ in SUBJECTS:
            c = QComboBox()
            for k, p in PROVIDERS.items():
                c.addItem(p["name"], k)
            c.setCurrentIndex(max(0, c.findData((s.get("providers") or {}).get(code))))
            self.prov[code] = c
            form.addRow(name, c)
        lay.addLayout(form)
        lay.addLayout(hrow(None, button("Save", "Primary", self._save_providers)))
        self.body.addWidget(f)

    def _rest_of_page(self, ctx, s):
        lean = self.lean
        # Data
        f, lay = card("Data")
        self.data_label = label("", "Muted")
        lay.addWidget(self.data_label)
        self.mode_label = None
        if not lean:
            self.mode_label = label("")
            lay.addWidget(self.mode_label)
        lay.addLayout(hrow(button("Open data folder", None, lambda: self._open(ctx.paths.root)),
                           button("Change data folder...", None, self._change_dir),
                           button("Check data integrity", None, self._check), None))
        if not lean:
            lay.addLayout(hrow(button("Switch real / demo data", "Primary", self._toggle_demo),
                               button("Reset demo data", None, self._reset_demo), None))
        self.body.addWidget(f)

        # Shared content (v0.6.0)
        from app.ui.content_ui import ContentCard
        self.content_card = ContentCard(self)
        self.body.addWidget(self.content_card.frame)
        from app import edition
        self.google_card = None
        if not edition.is_student():          # v0.11.0: Kagay Jr is built without the Google connection
            from app.ui.google_ui import GoogleCard          # v0.10.0: Studio computers connect Google Drive
            self.google_card = GoogleCard(self)
            self.body.addWidget(self.google_card.frame)
        self.premium_card = None
        if not edition.is_student():          # v0.16.0: Premium credits are looked after from the Studio
            from app.ui.premium_ui import PremiumCard
            self.premium_card = PremiumCard(self)
            if self.lean:
                self.body.insertWidget(1, self.premium_card.frame)     # 0.16.8: on Jane, straight after About
            else:
                self.body.addWidget(self.premium_card.frame)
        self.learner_premium_card = None
        if not edition.is_studio():           # 5 Dec 2026: a learner's computer connects to the Premium tutor
            from app.ui.premium_learner_ui import LearnerPremiumCard
            self.learner_premium_card = LearnerPremiumCard(self)
            self.body.addWidget(self.learner_premium_card.frame)

        # Backups
        f, lay = card("Backups")
        lay.addWidget(label("Automatic backups run once a day while the app is open; the last 14 are kept. Manual backups are "
                            "kept until you delete them. Backups are ordinary unencrypted .zip files - anyone with the file "
                            "can read it, so store external copies somewhere protected.", "Muted"))
        self.backup_status = label("")
        lay.addWidget(self.backup_status)
        b = s.get("backup") or {}
        self.auto = QCheckBox("Automatic daily backups")
        self.auto.setChecked(bool(b.get("auto_enabled", True)))
        self.ext = QLineEdit(b.get("external_dir") or "")
        self.ext.setPlaceholderText("Optional second location, e.g. an external drive")
        lay.addLayout(hrow(self.auto, self.ext, button("Choose...", None, self._choose_ext),
                           button("Save", None, self._save_backup_cfg)))
        self.incl_src = QCheckBox("Include original source files")
        lay.addLayout(hrow(button("Back up now...", "Primary", self._backup_now), self.incl_src, None,
                           button("Restore from a backup...", None, self._restore),
                           button("Open backups folder", None, lambda: self._open(ctx.paths.backups))))
        self.body.addWidget(f)

        # Export
        self.levels, self.counts = {}, None
        if not lean:
            self._export_card()
        self._rules_card(s)
        if not lean:
            self._learner_cards(s)

        # Diagnostics and deletion
        f, lay = card("Logs" if lean else "Diagnostics and deletion")
        row = [button("Open log folder", None, lambda: self._open(ctx.paths.logs)),
               button("Export logs...", None, self._export_logs), None]
        if not lean:
            row.append(button("Delete all student data...", "Danger", self._delete_all))
        lay.addLayout(hrow(*row))
        self.body.addWidget(f)
        self.body.addStretch(1)

    def _export_card(self):
        f, lay = card("Export student data")
        for k, (t, d) in export.LEVELS.items():
            rb = QRadioButton(t)
            self.levels[k] = rb
            lay.addWidget(rb)
            desc = label(d, "Small")
            desc.setContentsMargins(26, 0, 0, 4)
            lay.addWidget(desc)
        self.levels["summary"].setChecked(True)
        self.counts = label("", "Small")
        lay.addWidget(self.counts)
        lay.addLayout(hrow(None, button("Export...", "Primary", self._export)))
        self.body.addWidget(f)

    def _rules_card(self, s):
        f, lay = card("Repository and assessment rules")
        form = QFormLayout()
        self.retention = QComboBox()
        self.retention.addItem("Keep a copy of every imported original", "keep")
        self.retention.addItem("Remove originals after extraction (limits later re-checking)", "remove_after_extraction")
        self.retention.setCurrentIndex(max(0, self.retention.findData(s.get("source_retention"))))
        self.retry = QSpinBox()
        self.retry.setRange(1, 10)
        self.retry.setValue(int(s.get("report_retry_limit", 3)))
        self.plimit = QSpinBox()
        self.plimit.setRange(4000, 200000)
        self.plimit.setSingleStep(5000)
        self.plimit.setValue(int(s.get("prompt_char_limit", 30000)))
        form.addRow("Imported originals", self.retention)
        form.addRow("Report correction attempts", self.retry)
        form.addRow("Default prompt length limit", self.plimit)
        lay.addLayout(form)
        lay.addWidget(label("<b>Source hierarchy</b> - when verified sources disagree, higher sources are preferred and the "
                            "conflict is flagged for review.", None))
        self.hier = QListWidget()
        self.hier.addItems(s.get("source_hierarchy") or [])
        self.hier.setMaximumHeight(170)
        lay.addWidget(self.hier)
        lay.addLayout(hrow(button("Move up", None, lambda: self._mv(-1)), button("Move down", None, lambda: self._mv(1)), None))
        lay.addWidget(label("<b>Confidence-based auto-approval</b> of AI-extracted repository content. Leave off until a "
                            "category has been checked for reliability; even when on, only high-confidence items whose text is "
                            "found in the source are approved.", None))
        self.auto_ap = {}
        for k, t in (("question_extraction", "Question extraction"), ("mark_scheme", "Mark schemes"),
                     ("lo_mapping", "Objective mappings")):
            cb = QCheckBox(t)
            cb.setChecked(bool((s.get("auto_approve") or {}).get(k)))
            self.auto_ap[k] = cb
            lay.addWidget(cb)
        lay.addLayout(hrow(None, button("Save rules", "Primary", self._save_rules)))
        self.body.addWidget(f)

    def _learner_cards(self, s):
        # Wellbeing
        f, lay = card("Wellbeing")
        wb = s.get("wellbeing") or {}
        self.wb_on = QCheckBox("Show rest-day, curfew and break reminders before starting a session")
        self.wb_on.setChecked(bool(wb.get("enabled", True)))
        self.rest = QComboBox()
        self.rest.addItems(["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"])
        self.rest.setCurrentIndex(int(wb.get("rest_day", 6)))
        self.curfew = QLineEdit(wb.get("curfew", "21:00"))
        self.brk = QSpinBox()
        self.brk.setRange(0, 120)
        self.brk.setValue(int(wb.get("break_minutes", 15)))
        form = QFormLayout()
        form.addRow("", self.wb_on)
        form.addRow("Rest day", self.rest)
        form.addRow("Finish sessions by (HH:MM)", self.curfew)
        form.addRow("Break between sessions (min)", self.brk)
        lay.addLayout(form)
        lay.addLayout(hrow(None, button("Save", "Primary", self._save_wb)))
        self.body.addWidget(f)

        # Revision planner (v0.5.0)
        f, lay = card("Revision planner")
        pl = {**planner.DEFAULTS, **(s.get("planner") or {})}
        self.pl_on = QCheckBox("Show a weekly plan on Home that mixes new objectives with due revision")
        self.pl_on.setChecked(bool(pl.get("enabled", True)))
        self.pl_n = QSpinBox()
        self.pl_n.setRange(1, 4)
        self.pl_n.setValue(int(pl.get("sessions_per_day", 2)))
        form = QFormLayout()
        form.addRow("", self.pl_on)
        form.addRow("Sessions per study day", self.pl_n)
        lay.addLayout(form)
        lay.addWidget(label("The rest day comes from Wellbeing above. Revision checks are placed on the day they fall "
                            "due; the rest is filled from the recommended next objectives. The plan is worked out "
                            "fresh each time, so it adapts as results come in. Nothing is stored.", "Small"))
        lay.addLayout(hrow(None, button("Save", "Primary", self._save_planner)))
        self.body.addWidget(f)

    # ---------------------------------------------------------------- refresh
    def refresh(self):
        db = self.ctx.db
        try:
            self.content_card.refresh()
            if self.google_card is not None:
                self.google_card.refresh()
            if self.premium_card is not None:
                self.premium_card.refresh()
            if self.learner_premium_card is not None:
                self.learner_premium_card.refresh()
        except Exception as exc:  # noqa: BLE001 - the rest of Settings must still show
            from app.logging_setup import log_error
            log_error("Shared content status could not be shown", exc)
        from app.config import WHATS_NEW
        from app.core import upgrade
        sv = upgrade.schema_versions(db)
        hist = self.ctx.settings.get("upgrade_history") or []
        last = hist[-1] if hist else None
        notes = "".join(f"<li>{n}</li>" for n in WHATS_NEW.get(APP_VERSION, []))
        self.about.setText(
            f"<b>{APP_NAME} version {APP_VERSION}</b> (the same number appears in Windows Settings &gt; Apps).<br>"
            f"Database versions: repository v{sv['repository']}, student v{sv['student']}.<br>"
            + (f"Last upgrade: from {last['from']} to {last['to']} on {self.ctx.fmt_date(last['at'], True)}"
               + (f"; backup taken first: {Path(last['backup']).name}" if last.get('backup') else "") + ".<br>"
               if last else "")
            + f"<br><b>What's new in {APP_VERSION}:</b><ul>{notes}</ul>"
            "New versions are offered here automatically (or press <i>Check for updates now</i>). You choose when to "
            "install; your data is backed up first and is never changed by installing.")
        u = self.ctx.settings.get("updates") or {}
        if not self.update_status.text():
            self.update_status.setText("Last checked for updates: " + (self.ctx.fmt_date(u["last_check"], True)
                                                                       if u.get("last_check") else "not yet"))
        self.data_label.setText(f"Data folder: {self.ctx.paths.root}")
        if self.mode_label is not None:
            self.mode_label.setText("<b>Using DEMO data</b> (separate files; invented content)." if db.demo else
                                    "<b>Using real student data.</b>")
        b = self.ctx.settings.get("backup") or {}
        txt = f"Last successful automatic backup: {self.ctx.fmt_date(b.get('last_success'), True)}"
        if b.get("last_failure"):
            txt += (f"<br><span style='color:#b42318'>Last failure: {self.ctx.fmt_date(b['last_failure'], True)} - "
                    f"{b.get('last_failure_reason') or ''}</span>")
        self.backup_status.setText(txt)
        if self.counts is None:
            return
        c = export.preview_counts(db)
        self.counts.setText(f"Currently stored: {c['objectives']} objectives, {c['sessions']} sessions, {c['evidence']} "
                            f"evidence items, {c['prompts']} saved prompts, {c['submissions']} pasted reports.")

    # ---------------------------------------------------------------- updates
    def _check_updates(self):
        win = self.window()
        if hasattr(win, "updates"):
            win.updates.check(manual=True, on_status=self.update_status.setText)

    def _save_update_cfg(self):
        u = dict(self.ctx.settings.get("updates") or {})
        u["auto_check"] = self.auto_update.isChecked()
        self.ctx.settings.set("updates", u)

    # ---------------------------------------------------------------- actions
    def _audit(self, key, prior, new):
        if prior != new:
            repository.record_config_change(self.ctx.db, key, prior, new)

    def _apply_display(self):
        s = self.ctx.settings
        s.data["display_name"] = self.name.text().strip()
        s.data["font_size"] = self.font.value()
        s.data["high_contrast"] = self.hc.isChecked()
        s.data["classic_ui"] = self.classic.isChecked()
        s.data["date_format"] = self.datefmt.currentData()
        s.data["datetime_format"] = self.datefmt.currentData() + " %H:%M"
        s.save()
        st = curriculum.get_student(self.ctx.db)
        self.ctx.db.student.execute("UPDATE students SET display_name=? WHERE student_id=?",
                                    (self.name.text().strip() or None, st["student_id"]))
        self.ctx.notify("theme")

    def _save_providers(self):
        new = {c: w.currentData() for c, w in self.prov.items()}
        self._audit("providers", self.ctx.settings.get("providers"), new)
        self.ctx.settings.set("providers", new)
        info(self, "Saved", "New sessions will use these AI tutors. Open sessions keep the tutor they were prepared for.")

    def _save_rules(self):
        s = self.ctx.settings
        hier = [self.hier.item(i).text() for i in range(self.hier.count())]
        aa = dict(s.get("auto_approve") or {})
        aa.update({k: cb.isChecked() for k, cb in self.auto_ap.items()})
        for k, v in (("source_retention", self.retention.currentData()), ("report_retry_limit", self.retry.value()),
                     ("prompt_char_limit", self.plimit.value()), ("source_hierarchy", hier), ("auto_approve", aa)):
            self._audit(k, s.get(k), v)
            s.data[k] = v
        s.save()
        info(self, "Saved", "Rules saved. Changes are recorded in the configuration audit log.")

    def _save_wb(self):
        new = {"enabled": self.wb_on.isChecked(), "rest_day": self.rest.currentIndex(), "curfew": self.curfew.text().strip(),
               "break_minutes": self.brk.value()}
        self._audit("wellbeing", self.ctx.settings.get("wellbeing"), new)
        self.ctx.settings.set("wellbeing", new)
        info(self, "Saved", "Wellbeing settings saved.")

    def _save_planner(self):
        new = {"enabled": self.pl_on.isChecked(), "sessions_per_day": self.pl_n.value()}
        self._audit("planner", self.ctx.settings.get("planner"), new)
        self.ctx.settings.set("planner", new)
        info(self, "Saved", "Planner settings saved. Home shows the new plan.")

    def _mv(self, d):
        r = self.hier.currentRow()
        j = r + d
        if r < 0 or j < 0 or j >= self.hier.count():
            return
        it = self.hier.takeItem(r)
        self.hier.insertItem(j, it)
        self.hier.setCurrentRow(j)

    def _open(self, p: Path):
        p.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(p)))

    def _change_dir(self):
        d = QFileDialog.getExistingDirectory(self, "Choose a new data folder")
        if not d:
            return
        if not ask(self, "Change data folder", f"Use {d} for data from the next start?\n\nCopy your current data there first "
                                               "(recommended), or the app will start with an empty folder there.",
                   "Copy data and switch", "Cancel"):
            return
        import shutil
        try:
            target = Path(d)
            target.mkdir(parents=True, exist_ok=True)
            self.ctx.db.close()
            for f in self.ctx.paths.root.iterdir():
                dest = target / f.name
                if f.is_dir():
                    shutil.copytree(f, dest, dirs_exist_ok=True)
                else:
                    shutil.copy2(f, dest)
            set_data_dir(target)
            self.ctx.db.open()
            info(self, "Data folder changed", f"Your data was copied to {target}. Please close and reopen the app to use it. "
                                              f"The old folder ({self.ctx.paths.root}) was left untouched.")
        except Exception as exc:
            try:
                self.ctx.db.open()
            except Exception:
                pass
            show_error(self, "The data could not be copied to the new folder.", exc)

    def _check(self):
        res = []
        for p in (self.ctx.db.repo_path, self.ctx.db.student_path):
            ok, msg = integrity_check(p)
            res.append(f"{p.name}: {'OK' if ok else 'PROBLEM - ' + msg}")
        self.ctx.db.log_app_event("integrity_check", "; ".join(res))
        info(self, "Integrity check", "\n".join(res))

    def _toggle_demo(self):
        to_demo = not self.ctx.db.demo
        if ask(self, "Switch data", "Switch to the DEMO data set? Demo data is invented and stored in separate files; your "
                                    "real records are untouched." if to_demo else "Switch back to your real data?", "Switch"):
            self.ctx.settings.set("demo_mode", to_demo)
            self.ctx.notify("mode")

    def _reset_demo(self):
        if not self.ctx.db.demo:
            warn(self, "Reset demo", "Switch to demo data first. Reset never touches real records.")
            return
        if ask(self, "Reset demo data", "Delete all demo data and start the demo again? Real records are not affected.", "Reset"):
            self.ctx.notify("reset_demo")

    def _choose_ext(self):
        d = QFileDialog.getExistingDirectory(self, "Choose external backup folder")
        if d:
            self.ext.setText(d)

    def _save_backup_cfg(self):
        b = dict(self.ctx.settings.get("backup") or {})
        b["auto_enabled"] = self.auto.isChecked()
        b["external_dir"] = self.ext.text().strip()
        self.ctx.settings.set("backup", b)
        info(self, "Saved", "Backup settings saved.")

    def _backup_now(self):
        d = QFileDialog.getExistingDirectory(self, "Where should the backup go?", str(self.ctx.paths.backups))
        if not d:
            return
        try:
            p = backup.create_backup(self.ctx.db, self.ctx.paths, self.ctx.settings, "manual", Path(d),
                                     self.incl_src.isChecked())
        except backup.BackupError as exc:
            warn(self, "Backup failed", str(exc))
            return
        except Exception as exc:
            show_error(self, "The backup failed.", exc)
            return
        info(self, "Backup saved", f"Backup verified and saved:\n{p}")

    def _restore(self):
        d = RestoreDialog(self, self.ctx)
        if d.exec() and d.chosen:
            if not ask(self, "Restore", f"Restore {d.chosen.name}?\n\nYour current data will be replaced. A safety backup of it "
                                        "is made first, so this can be undone.", "Restore"):
                return
            try:
                safety, msg = backup.restore_backup(self.ctx.db, self.ctx.paths, self.ctx.settings, d.chosen)
            except backup.BackupError as exc:
                warn(self, "Restore not done", str(exc))
                return
            except Exception as exc:
                show_error(self, "The restore failed.", exc)
                return
            info(self, "Restored", msg)
            self.ctx.notify("restored")

    def _export(self):
        level = next(k for k, rb in self.levels.items() if rb.isChecked())
        t, desc = export.LEVELS[level]
        if not ask(self, f"Export: {t}", f"{desc}\n\nThe file is created on this computer only. Continue?", "Choose location"):
            return
        d = QFileDialog.getExistingDirectory(self, "Export to folder", str(self.ctx.paths.exports))
        if d:
            try:
                p = export.export(self.ctx.db, level, Path(d))
                self.ctx.db.log_app_event("export", f"{level} -> {p}")
                info(self, "Exported", f"Saved {p}")
            except Exception as exc:
                show_error(self, "The export failed.", exc)

    def _export_logs(self):
        if not ask(self, "Export logs", "Logs can contain file paths and technical details. Export them only to share with "
                                        "someone helping you troubleshoot.", "Continue"):
            return
        d = QFileDialog.getExistingDirectory(self, "Export logs to", str(Path.home()))
        if d:
            p = export.export_logs(self.ctx.paths.logs, Path(d))
            info(self, "Exported", f"Saved {p}")

    def _delete_all(self):
        d = DeleteDialog(self)
        if not d.exec():
            return
        db = self.ctx.db
        if d.backup_first.isChecked():
            try:
                backup.create_backup(db, self.ctx.paths, self.ctx.settings, "pre-delete")
            except Exception as exc:
                show_error(self, "The backup before deletion failed, so nothing was deleted.", exc)
                return
        try:
            with db.tx(db.student):
                for t in ("learning_sessions", "status_overrides", "student_error_log", "recommendations", "evidence_reviews"):
                    db.student.execute(f"DELETE FROM {t}")
                db.student.execute("UPDATE student_lo_progress SET status='not_started', mastery_stage='none', activity_count=0, "
                                   "evidence_count=0, total_time_seconds=0, last_activity_at=NULL, last_evidence_at=NULL, "
                                   "latest_score_pct=NULL, overall_score_pct=NULL, provisional_at=NULL, confirmed_at=NULL, "
                                   "ever_confirmed=0, retention_status='n/a', retention_interval_days=NULL, next_review_at=NULL, "
                                   "consecutive_low=0, conflict_flag=0, pending_review_count=0, status_reason=NULL, updated_at=?",
                                   (now_iso(),))
                db.student.execute("UPDATE students SET display_name=NULL")
            db.student.execute("VACUUM")
            db.log_app_event("student_data_deleted", "all student records")
        except Exception as exc:
            show_error(self, "Deletion failed; nothing was changed.", exc)
            return
        info(self, "Deleted", "All student learning records were deleted. The curriculum register and repository were kept.")
        self.ctx.notify("evidence")


class RestoreDialog(QDialog):
    def __init__(self, parent, ctx):
        super().__init__(parent)
        self.setWindowTitle("Restore from a backup")
        self.resize(820, 460)
        self.ctx, self.chosen = ctx, None
        v = QVBoxLayout(self)
        v.addWidget(label("Each backup is checked (checksums and database integrity) before it can be restored.", "Muted"))
        self.items = backup.list_backups(ctx.paths, ctx.settings, verify=True)
        self.t = Table(["Created", "Kind", "Data set", "Check", "File"], stretch=4)
        self.t.fill([[ctx.fmt_date(b.created_at, True), b.kind, "demo" if b.demo else "real",
                      "OK" if b.valid else f"NOT USABLE: {b.message}", str(b.path)] for b in self.items], self.items)
        v.addWidget(self.t, 1)
        bb = QDialogButtonBox(QDialogButtonBox.Cancel)
        other = bb.addButton("Choose another file...", QDialogButtonBox.ActionRole)
        other.clicked.connect(self._other)
        ok = bb.addButton("Restore selected", QDialogButtonBox.AcceptRole)
        ok.clicked.connect(self._pick)
        bb.rejected.connect(self.reject)
        v.addWidget(bb)

    def _pick(self):
        b = self.t.selected_payload()
        if not b:
            return
        if not b.valid:
            warn(self, "Not usable", f"This backup cannot be restored: {b.message}")
            return
        self.chosen = b.path
        self.accept()

    def _other(self):
        p, _ = QFileDialog.getOpenFileName(self, "Backup file", "", "Backups (*.zip)")
        if p:
            ok, msg = backup.verify_backup(Path(p))
            if not ok:
                warn(self, "Not usable", msg)
                return
            self.chosen = Path(p)
            self.accept()


class DeleteDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("Delete all student data")
        v = QVBoxLayout(self)
        v.addWidget(banner("<b>This permanently deletes:</b> every session, saved prompt, pasted report, evidence item, mark, "
                           "review decision, difficulty record, recommendation and the display name.<br><b>Kept:</b> the "
                           "curriculum register, the repository and existing backup files.", "err"))
        self.backup_first = QCheckBox("Make a backup first (recommended)")
        self.backup_first.setChecked(True)
        v.addWidget(self.backup_first)
        self.confirm = QLineEdit()
        self.confirm.setPlaceholderText("Type DELETE to confirm")
        v.addWidget(self.confirm)
        bb = QDialogButtonBox(QDialogButtonBox.Cancel)
        self.ok = bb.addButton("Delete permanently", QDialogButtonBox.AcceptRole)
        self.ok.setEnabled(False)
        self.confirm.textChanged.connect(lambda t: self.ok.setEnabled(t.strip() == "DELETE"))
        self.ok.clicked.connect(self.accept)
        bb.rejected.connect(self.reject)
        v.addWidget(bb)
