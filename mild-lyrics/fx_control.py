"""The Stereo Enhancer's controls: its settings in gui.json, the user's presets, the rules that
pick a preset by genre or artist (and a song's own), and handing it all to the player. The
toolbar's button, the popover (fx_popup), the Sound page and the keys all go through Fx.
The sound itself: enhancer.py. Notes: docs/notes/mild-lyrics/enhancer.md."""
from __future__ import annotations

import pathlib

import enhancer as E

DEFAULTS = {
    "fx_on": False,             # the enhancer heard
    "fx_state": {},             # enhancer.State.to_dict() of the user's own settings ({}: flat)
    "fx_preset": "Flat",        # the preset those settings came from ("": changed since)
    "fx_rules": [],             # [{"by": "genre"|"artist", "is": str, "preset": name}]
    "fx_songs": {},             # song key -> preset name: a song's own
    "fx_video": False,          # lyric videos' sound through the enhancer
    "fx_auto": True,            # the rules and songs' own presets are followed
    "fx_system": False,         # Linux: every app through a PipeWire sink of ours (enhancer_pw)
}
CUSTOM = "Custom"


def song_key(t: dict | None) -> str:
    if not t:
        return ""
    return f"{str(t.get('title') or '').strip().casefold()}\x1f{str(t.get('artist') or '').strip().casefold()}"


class Fx:
    """One for the window. `v`: lyrics_gui's window (settings are its attributes, saved by its
    autosave); `player`: local_player.LocalPlayer."""

    def __init__(self, v, player) -> None:
        self.v, self.player = v, player
        self.path = None if v.args.no_persist else pathlib.Path(v.config_dir()) / "fx_presets.json"
        self.mine: dict = E.load_presets(self.path) if self.path is not None else {}
        self.auto_name = ""             # the preset a rule or the song picked, "" when none
        self._for_song = None           # the song the rules were last looked at for
        self.sys = None                 # enhancer_pw.SystemWide, once the mode is first on
        self.out = {"kind": "", "name": ""}     # output_kind.current(): where the sound goes now
        self._out_watch = None
        player.changed.connect(self._song_maybe)
        self.push()
        self.watch_output()

    # ---- what is set
    def base(self) -> E.State:
        """The user's own settings (on/off and plugins included)."""
        s = E.State.from_dict(dict(self.v.fx_state or {}))
        s.on = bool(self.v.fx_on)
        return s

    def state(self) -> E.State:
        """What is heard: the user's settings, or the preset a rule picked for this song."""
        s = self.base()
        if self.auto_name and self.v.fx_auto:
            vals = self.preset_values(self.auto_name)
            if vals is not None:
                return E.apply_preset(s, vals)
        return s

    def preset_name(self) -> str:
        return self.auto_name if (self.auto_name and self.v.fx_auto) else (self.v.fx_preset or CUSTOM)

    def presets(self) -> list[tuple[str, bool]]:
        """(name, the user's own) of every preset, built-in first."""
        return [(n, False) for n in E.PRESETS] + [(n, True) for n in sorted(self.mine, key=str.casefold)
                                                   if n not in E.PRESETS]

    def preset_values(self, name: str) -> dict | None:
        if name in self.mine:
            got = dict(self.mine[name])
            for k in E.LISTENER:                # the listener's own (balance, mono…) stay theirs
                got.pop(k, None)
            return got
        return E.PRESETS.get(name)

    # ---- changes
    def set(self, s: E.State, preset: str | None = "") -> None:
        """New settings of the user's own: kept, and heard. `preset` names where they came from
        ("" a hand change: Custom; None: keep the name)."""
        s = E.State.from_dict(s.to_dict())
        self.v.fx_state = {k: v for k, v in s.to_dict().items() if k != "on"}     # a new dict: never edited in place
        self.v.fx_on = s.on
        if preset is not None:
            self.v.fx_preset = preset
        self.auto_name = ""             # a hand change wins over a rule, for this song
        self.push()

    def change(self, **kw) -> None:
        """One or more fields changed by hand (a slider, a knob)."""
        s = self.state()                # from what is heard: a rule's preset becomes the start
        for k, val in kw.items():
            setattr(s, k, val)
        self.set(s)

    def toggle(self, on: bool | None = None) -> bool:
        on = (not self.v.fx_on) if on is None else bool(on)
        if on:
            why = E.usable()
            if why:
                self.v.toast(why)
                return False
        self.v.fx_on = on
        self.push()
        return on

    def use_preset(self, name: str) -> None:
        vals = self.preset_values(name)
        if vals is None:
            return
        s = E.apply_preset(self.base(), vals)
        s.on = True if E.usable() == "" else self.base().on
        self.set(s, preset=name)

    def band_count(self, n: int) -> None:
        s = self.state()
        if len(s.bands) != n:
            s.bands = E.resample_bands(s.bands, n)
            self.set(s, preset=None)

    def reset(self) -> None:
        self.use_preset("Flat")

    # ---- the user's presets
    def save_as(self, name: str) -> bool:
        name = " ".join(str(name).split())[:40]
        if not name or name in E.PRESETS or name == CUSTOM:
            return False
        vals = self.state().to_dict()
        for k in E.LISTENER:
            vals.pop(k, None)
        self.mine = {**self.mine, name: vals}
        self._write()
        self.v.fx_preset = name
        return True

    def delete(self, name: str) -> None:
        if name in self.mine:
            self.mine = {k: v for k, v in self.mine.items() if k != name}
            self._write()
            if self.v.fx_preset == name:
                self.v.fx_preset = CUSTOM
            self.v.fx_rules = [r for r in self.v.fx_rules or [] if r.get("preset") != name]
            self.v.fx_songs = {k: p for k, p in (self.v.fx_songs or {}).items() if p != name}

    def rename(self, old: str, new: str) -> bool:
        new = " ".join(str(new).split())[:40]
        if old not in self.mine or not new or new in E.PRESETS or new in self.mine or new == CUSTOM:
            return False
        self.mine = {(new if k == old else k): v for k, v in self.mine.items()}
        self._write()
        if self.v.fx_preset == old:
            self.v.fx_preset = new
        self.v.fx_rules = [dict(r, preset=new) if r.get("preset") == old else r for r in self.v.fx_rules or []]
        self.v.fx_songs = {k: (new if p == old else p) for k, p in (self.v.fx_songs or {}).items()}
        return True

    def import_file(self, path: str) -> int:
        """Presets from a file export_file wrote (or one preset's values): how many were taken."""
        got = E.load_presets(pathlib.Path(path))
        if not got:
            return 0
        self.mine = {**self.mine, **{k: v for k, v in got.items() if k not in E.PRESETS}}
        self._write()
        return len(got)

    def export_file(self, path: str) -> None:
        E.save_presets(self.mine, pathlib.Path(path))

    def _write(self) -> None:
        if self.path is not None:
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                E.save_presets(self.mine, self.path)
            except OSError as e:
                self.v.toast(f"presets not saved: {e}")

    # ---- rules: a preset by genre or artist, or a song's own
    def add_rule(self, by: str, value: str, preset: str) -> None:
        value = " ".join(str(value).split())
        if by not in ("genre", "artist") or not value or self.preset_values(preset) is None:
            return
        rules = [r for r in self.v.fx_rules or [] if not (r.get("by") == by and r.get("is", "").casefold() == value.casefold())]
        self.v.fx_rules = rules + [{"by": by, "is": value, "preset": preset}]
        self._song_maybe(force=True)

    def drop_rule(self, i: int) -> None:
        rules = list(self.v.fx_rules or [])
        if 0 <= i < len(rules):
            del rules[i]
            self.v.fx_rules = rules
            self._song_maybe(force=True)

    def song_preset(self, preset: str | None) -> None:
        """The song playing gets its own preset (None: not any more)."""
        k = song_key(self.player.current)
        if not k:
            return
        songs = {a: b for a, b in (self.v.fx_songs or {}).items() if a != k}
        if preset and self.preset_values(preset) is not None:
            songs[k] = preset
        self.v.fx_songs = songs
        self._song_maybe(force=True)

    def picked_for(self, t: dict | None) -> str:
        """The preset the rules give song `t`: its own first, then genre, then artist; ""."""
        if not t:
            return ""
        own = (self.v.fx_songs or {}).get(song_key(t))
        if own and self.preset_values(own) is not None:
            return own
        genre = str(t.get("genre") or "").casefold()
        artists = {a.strip().casefold() for a in str(t.get("artist") or "").split(",") if a.strip()}
        for by in ("genre", "artist"):
            for r in self.v.fx_rules or []:
                if r.get("by") != by or self.preset_values(r.get("preset", "")) is None:
                    continue
                want = str(r.get("is") or "").casefold()
                if (by == "genre" and genre and (want == genre or want in genre.split("/"))) or \
                        (by == "artist" and want in artists):
                    return r["preset"]
        return ""

    def _song_maybe(self, force: bool = False) -> None:
        t = self.player.current
        if t is self._for_song and not force:
            return
        self._for_song = t
        name = self.picked_for(t) if self.v.fx_auto else ""
        if name != self.auto_name:
            self.auto_name = name
            self.push()

    # ---- to the player
    def system_why(self) -> str:
        """"" when system-wide can run here, else why not."""
        import enhancer_pw as PW
        return PW.available()

    def push(self) -> None:
        s = self.state()
        if s.on and self.v.fx_system and not self.system_why():
            if self.sys is None:
                import enhancer_pw as PW
                self.sys = PW.SystemWide()
            self.sys.want(s)
            # Heard through the sink, not twice; but the sink cannot do fake stereo or Speakers,
            # so the app's own songs get just those two from its own chain.
            only = E.State(on=True, mono_widen=s.mono_widen, speakers=self._speakers(s))
            self.player.set_fx(only if (only.mono_widen or only.speakers) else None)
            return
        if self.sys is not None:
            self.sys.want(None)
        s.speakers = self._speakers(s)
        self.player.set_fx(s if s.on else None)

    def _speakers(self, s: E.State) -> float:
        """Speakers is for speakers: held off on headphones by itself."""
        return 0.0 if self.out["kind"] == "headphones" else s.speakers

    # ---- where the sound goes
    def watch_output(self) -> None:
        """Asks where the sound goes now, and again whenever the system's outputs change."""
        try:
            from PyQt6.QtCore import QObject, pyqtSignal
            from PyQt6.QtMultimedia import QMediaDevices
        except Exception:                       # noqa: BLE001
            return
        if self._out_watch is None:
            class Watch(QObject):
                got = pyqtSignal(object)
            w = Watch()
            w.got.connect(self._output_is)
            w.devices = QMediaDevices(w)        # held: its signal goes with it
            w.devices.audioOutputsChanged.connect(self.watch_output)
            self._out_watch = w
        self.check_output()

    def check_output(self) -> None:
        """output_kind.current() on a thread of its own (wpctl, ~40 ms), the answer back here."""
        import threading
        import output_kind as OK
        w = self._out_watch
        if w is None:
            return
        try:
            from PyQt6.QtMultimedia import QMediaDevices
            desc = QMediaDevices.defaultAudioOutput().description()     # Qt asked on its own thread
        except Exception:                       # noqa: BLE001
            desc = ""
        threading.Thread(target=lambda: w.got.emit(OK.current(desc)), daemon=True,
                         name="output-kind").start()

    def _output_is(self, out: dict) -> None:
        if out != self.out:
            self.out = out
            self.push()                 # Speakers on or held off
            self.v.update()

    def quit(self) -> None:
        """The window closes: the sink stopped and the old default output back."""
        if self.sys is not None:
            self.sys.stop_now()

    def status(self) -> str:
        """One line for the popover and page: what is heard, or why not."""
        if not self.v.fx_on:
            return "Off"
        if self.v.fx_system and not self.system_why() and self.sys is not None:
            if self.sys.running():
                return f"{self.preset_name()} · system-wide: every app on this computer"
            return self.sys.why or "system-wide: starting…"
        why = E.usable()
        if why:
            return why
        heard = self.player.fx_heard()
        name = self.preset_name()
        auto = " (picked for this song)" if self.auto_name and self.v.fx_auto else ""
        if heard == "":
            st = self.player.fx_stats()
            lim = f" · limiter {st['reduced_db']:.0f} dB" if st.get("reduced_db", 0) >= 1 else ""
            return f"{name}{auto}{lim}"
        if heard == "not playing":
            return f"{name}{auto} · plays with Mild Lyrics' own player"
        if heard == "on the speaker":
            return f"{name}{auto} · rendered for the speaker (a change takes a few seconds)"
        return f"{name}{auto} · {heard}"
