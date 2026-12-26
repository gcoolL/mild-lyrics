"""What is asked before anything goes to somebody else: the lyric sources and Mild Lyrics' own server at
the start, then listening for Shazam and the Discord status. Notes: docs/notes/mild-lyrics/home_page.md."""

from __future__ import annotations

from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QCheckBox, QMessageBox

from plugins import plugin_store as ST
from system import our_server as OS
from ..config import app_dir
from ..defaults import SRC_ATTR, SRC_LABEL

# sends_told. Nothing is looked up in any but the last: a first start's setup, the question to put up at
# the next start, a no to it (asked again only when they want to go online), a yes.
SETUP, ASK, STAY, TOLD = "setup", "ask", "offline", "agreed"
HELD_SAYS = "Nothing is looked up until you agree"
ASK_AFTER = 700             # ms from the start to the question

# Asked once each, before the first use; the answer is kept in sends_agreed (the server's by our_server).
ASKS = {
    "sound": {
        "title": "Recognise songs by their sound?",
        "body": ["Mild Lyrics listens to a player that gives no usable song name for ten seconds. "
                 "It sends a fingerprint of the sound to Shazam, which belongs to Apple. The "
                 "recording itself stays on this computer."],
        "yes": "Listen", "no": "Not now",
    },
    "discord": {
        "title": "Show what you play on Discord?",
        "body": ["Everyone who can see your Discord profile sees the song you are playing, its artist "
                 "and cover, and how far along you are.",
                 "Settings ▸ Discord chooses what is shown."],
        "yes": "Show it", "no": "Not now",
    },
    "server": OS.SAYS,
}
SETTING_OF = {"recognise": "sound", "discord": "discord"}


class AskingFirst:
    """Nothing is looked up before the question about the sources is answered, and what sends
    something more is asked about once."""

    def _init_asking_first(self, args, config: dict) -> None:
        """After the settings it looks at. Runs that save nothing have nobody to ask."""
        told = str(config.get("sends_told") or "")
        unasked = bool(args.no_persist or getattr(args, "fixture", None))

        self.sends_told = (TOLD if unasked else told if told in (SETUP, ASK, STAY, TOLD)
                           else SETUP if self.first_run else ASK)
        self.our_server = unasked or OS.ok()
        self.sends_agreed = {k for k in str(config.get("sends_agreed") or "").split(",") if k in ASKS}
        ST.allowed = lambda: self.our_server

        for key, what in SETTING_OF.items():        # on already, from before it was asked
            if unasked or getattr(self, key, False):
                self.sends_agreed.add(what)

    def held(self) -> bool:
        """Whether nothing may be looked up yet. (Any thread.)"""
        return self.sends_told != TOLD

    def may_look(self) -> bool:
        """Whether something may be looked up besides the playing song's lyrics (Fetcher.asks): not before
        they agree, not in Offline. (Any thread.)"""
        home = self._home

        if home is not None:
            return not home.offline

        return not self.held() and (self.home_offline == "off" or (self.home_offline == "auto" and self.net_seen))

    def told(self, server: bool) -> None:
        """They agreed to the sources that are on, and to our server or not: what was held goes on."""
        was, self.sends_told = self.held(), TOLD

        self.set_server(server)
        self.autosave()
        if was:
            self.warm_spicy()
            self.homep().offline_changed()
            self.homep().net_watch()
            self.startup_updates()

    def stay_offline(self) -> None:
        """A no. Not asked again by itself: the lyrics, Home and Settings ▸ Home ▸ Offline each lead back."""
        self.sends_told = STAY

        self.autosave()
        self.homep().offline_changed()
        self.toast("offline: only what is on this computer")

    def set_server(self, on: bool) -> None:
        """Our own server may be used, or not any more."""
        was, self.our_server = self.our_server, bool(on)

        if not self.args.no_persist:
            OS.put(on)

        if on == was:
            return

        ST._error = ""                  # the plugin list looks again

        self._dr_rev += 1

        if on:
            self.listen_resume()
        else:
            self.listen.stop(quiet=True)
            self.remote.stop()

        self.connect.server_moved()

    def listen_resume(self) -> None:
        """A listen along from before a restart goes on, once our server may be used."""
        if self.our_server and not self.args.no_persist:
            self.listen.resume(app_dir("config") / "listen-resume.json")

    def ask_first(self) -> None:
        """At the start: the setup on a first one, else the question over whatever is shown."""
        if self.classic():
            if self.sends_told in (SETUP, ASK):
                self.told_classic()
        elif self.first_run or self.sends_told == SETUP:
            self.open_browse("home")
        elif self.sends_told == ASK:
            self.ask_sources()

    def ask_sources(self) -> None:
        """The setup's step about the sources, on its own over the lyrics or Home."""
        if self.classic():
            self.told_classic()
        elif not (self.dlg or {}).get("own") and (self.view != "browse" or self.homep().ob_step is None):
            self.homep().ob_ask()
            self.ask({"own": "sources"})

    def told_classic(self) -> None:
        """The same question, for the interface without a setup."""
        on = [SRC_LABEL[n] for n in self.src_order
              if getattr(self, SRC_ATTR[n], False) and (n != "genius" or self.genius_token)]
        box = QMessageBox(self)

        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("Look lyrics up online?")
        box.setText(f"What you play is sent to {len(on)} services")
        box.setInformativeText(
            "To find lyrics, each of them gets the title, artist, album and length of every song you play, "
            "and of the next few in your queue. They see your IP address with it, so each can tell what you "
            "listen to and when. They are run by others, some of them in China, and Mild Lyrics cannot see or "
            f"delete what they keep.\n\n{', '.join(on)}.\n\nSettings (M) ▸ Sources turns each on or off. "
            "Deezer, Apple and others get song names too, for covers and to match songs.\n\n"
            "Nothing is sent until you agree.")

        server = QCheckBox("Also use Mild Lyrics' own server, on Cloudflare: it sees your IP address, and is for\n"
                           "listen along, the phone remote, Connect, plugins and shared word splits")

        server.setChecked(OS.answer() != "no")
        box.setCheckBox(server)

        look = box.addButton("Agree and look lyrics up", QMessageBox.ButtonRole.AcceptRole)
        stay = box.addButton("Stay offline", QMessageBox.ButtonRole.RejectRole)

        box.setDefaultButton(stay)
        box.exec()
        if box.clickedButton() is look:
            self.told(server.isChecked())
        else:
            self.stay_offline()

    def agreed(self, what: str, then) -> bool:
        """Whether `what` (of ASKS) has been said yes to. If not it is asked now, and False: `then`
        is called after a yes given in the window, the classic interface's box answers at once."""
        if self.our_server if what == "server" else what in self.sends_agreed:
            return True

        said = ASKS[what]

        def yes(_dlg=None) -> None:
            if what == "server":
                self.set_server(True)
            else:
                self.sends_agreed.add(what)

            self.autosave()

        if self.classic():
            box = QMessageBox(self)

            box.setWindowTitle(said["title"])
            box.setText("\n\n".join(said["body"]))
            box.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
            box.setDefaultButton(QMessageBox.StandardButton.No)
            if box.exec() != QMessageBox.StandardButton.Yes:
                return False

            yes()
            return True

        self.ask({**said, "default_no": True, "ok": lambda dlg: (yes(dlg), then())})
        return False

    def _ask_first_soon(self) -> None:
        QTimer.singleShot(ASK_AFTER, self.ask_first)
