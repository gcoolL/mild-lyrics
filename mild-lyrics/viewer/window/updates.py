"""New versions of the program and of yt-dlp."""

from __future__ import annotations

import sys
import threading

from PyQt6.QtCore import Qt, QTimer, QUrl
from PyQt6.QtGui import QDesktopServices, QTextDocument
from PyQt6.QtWidgets import QCheckBox, QDialog, QHBoxLayout, QPushButton, QTextBrowser, QVBoxLayout

from online import ytdlp_fresh
from online.discord_presence import REPO_URL
from system import updater as UP
from ..about import APP_VERSION
from ..tuning import mono


class Updates:
    """New versions of the program and of yt-dlp."""

    def startup_updates(self) -> None:
        """The changelog for the update just installed, then the check.

        Both on a thread: GitHub is a network round trip, and the window
        should be drawing lyrics while it happens.
        """
        if getattr(self.args, "fixture", None) or self.held() or self._updates_seen:
            return                          # held: told() comes back here

        self._updates_seen = True
        was, self.last_version = self.last_version, APP_VERSION
        updated = bool(was) and UP.newer(APP_VERSION, was)

        if updated:
            QTimer.singleShot(4000, self.features.after_update)

        if updated and self.show_changelog:
            def notes():
                try:
                    self.changelog_ready.emit(UP.changes_between(was, APP_VERSION))
                except Exception:                           # noqa: BLE001
                    pass

            threading.Thread(target=notes, daemon=True).start()

        if self.update_check:
            self.check_updates()
            threading.Thread(target=self._fresh_ytdlp, daemon=True).start()

    @staticmethod
    def _fresh_ytdlp() -> None:
        """A newer yt-dlp from PyPI, for the next start (see ytdlp_fresh)."""
        try:
            got = ytdlp_fresh.refresh()

            if got:
                print(f"[ytdlp] {got} fetched; used from the next start", file=sys.stderr)

            got = ytdlp_fresh.refresh_deno()

            if got:
                print(f"[ytdlp] deno {got} fetched for YouTube's player checks", file=sys.stderr)
        except Exception as exc:                            # noqa: BLE001
            print(f"[ytdlp] no refresh: {exc}", file=sys.stderr)

    def check_updates(self, then_install: bool = False) -> None:
        def look():
            try:
                rel = UP.latest()
            except Exception as exc:                        # noqa: BLE001
                rel = {"error": str(exc)}

            self.update_found.emit(dict(rel or {}, install=then_install))

        threading.Thread(target=look, daemon=True).start()

    def on_update_found(self, rel: dict) -> None:
        if rel.get("error"):
            self.update_state = "offline"

            if rel.get("install"):
                self.toast(f"could not check for updates — {rel['error']}")

            return

        if not rel.get("tag") or not UP.newer(rel["tag"], APP_VERSION):
            self.update_state = "up to date"

            if rel.get("install"):
                self.toast(f"Mild Lyrics {APP_VERSION} is the latest")

            return

        self.update_rel = rel
        self.update_state = f"get {rel['tag'].lstrip('v')}"

        if self.auto_update or rel.get("install"):
            self.install_update()
            return

        self.toast(f"Mild Lyrics {rel['tag'].lstrip('v')} is out — "
                   f"Updates in the settings (M) installs it")

        self.toast_until = mono() + 7.0

    def update_now(self) -> None:
        """The settings row: install what was found, or look first."""
        if self._updating:
            return

        if self.update_rel:
            self.install_update()
        else:
            self.toast("checking for updates…")
            self.check_updates(then_install=True)

    def features_check(self) -> None:
        """The settings row: offer every missing feature again, declined ones too."""
        self.features.by_hand()

    def privacy_open(self) -> None:
        """The settings row: PRIVACY.md, in the browser."""
        QDesktopServices.openUrl(QUrl(f"{REPO_URL}/blob/main/PRIVACY.md"))
        self.toast("opening the privacy page in your browser")

    def install_update(self) -> None:
        if self._updating or not self.update_rel:
            return

        self._updating = True
        rel = self.update_rel
        self.update_state = "installing…"

        self.toast(f"updating to {rel['tag'].lstrip('v')}…")

        def work():
            ok, why = UP.install(rel)

            self.update_done.emit(ok, why)

        threading.Thread(target=work, daemon=True).start()

    def on_update_done(self, ok: bool, why: str) -> None:
        self._updating = False

        if not ok:
            self.update_state = "failed"

            self.toast(f"could not update — {why}")

            self.toast_until = mono() + 7.0

            return

        self.update_state = "restarting"

        self.toast("updated — restarting Mild Lyrics")
        self.autosave()
        UP.restart()
        QTimer.singleShot(400, self.tray_icon.quit)     # not close(): hidden in the tray, that ends nothing

    def on_changelog(self, releases) -> None:
        if not releases:
            return

        text = "\n\n".join(
            f"# {r['name']}\n\n{UP.release_markdown(r['notes'])}"
            for r in releases)
        dlg = QDialog(self)

        dlg.setWindowTitle(f"What's new in Mild Lyrics {APP_VERSION}")
        dlg.resize(720, 620)

        box = QVBoxLayout(dlg)
        view = QTextBrowser()

        view.setOpenExternalLinks(True)

        md = QTextDocument.MarkdownFeature

        view.document().setMarkdown(
            text, md.MarkdownDialectGitHub | md.MarkdownNoHTML)
        box.addWidget(view)

        row = QHBoxLayout()
        never = QCheckBox("Don't show changes after updates")

        row.addWidget(never)
        row.addStretch(1)

        done = QPushButton("Close")

        done.clicked.connect(dlg.close)
        row.addWidget(done)
        box.addLayout(row)

        def closed(_r=None):
            if never.isChecked():
                self.show_changelog = False

        dlg.finished.connect(closed)
        dlg.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dlg.show()
