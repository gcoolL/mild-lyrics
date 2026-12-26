"""Looks kept under a name."""

from __future__ import annotations

from PyQt6.QtWidgets import QMessageBox

from ..menu_tables import PRESETS, SPOTIFY_ASK


class Presets:
    """Looks kept under a name."""

    def preset_names(self) -> list:
        """Built in, then their own in the order made."""
        return [*PRESETS, *self.presets]

    def preset_values(self, name: str) -> dict | None:
        return PRESETS.get(name) or self.presets.get(name)

    def preset_step(self, delta: int) -> None:
        """‹ › through the presets, each applied as it comes up; saving is
        Share's "Save as preset"."""
        names = self.preset_names()
        at = names.index(self.preset) if self.preset in names else -1
        self.preset = names[(at + delta) % len(names)]

        self.put_settings(self.preset_values(self.preset))
        self.toast(f"preset: {self.preset}")
        self.update()

    def preset_save(self) -> None:
        """Keep the settings as they are now under a name, as a preset."""
        if not self.classic():
            self.ask({"title": "Save as a preset",
                      "body": ["Keeps your Text, Motion, Background, "
                               "Romanisation, Timing and Troll settings under "
                               "a name, so you can pick them again from "
                               "Preset."],
                      "input": "", "ph": "Preset name", "yes": "Save",
                      "need": True,
                      "ok": lambda d: self._preset_save_as(d["input"])})
            return

        name, ok = self.ask_text("Save as preset",
                                 "Name for a preset of your settings as they are now:")

        if ok:
            self._preset_save_as(name)

    def _preset_save_as(self, name: str) -> None:
        name = (name or "").strip()

        if not name:
            return

        if name in PRESETS:
            self.toast(f"“{name}” is taken by a built-in preset")
            return

        self.presets[name] = {k: self.menu_get(k) for k in PRESETS["default"]}
        self.preset = name

        self.toast(f"preset saved: {name}")
        self.update()

    def preset_remove(self) -> None:
        """Forget the preset that is on, if it is one of yours.

        The settings stay as they are: removing a name is not a reason to
        change the look under it. The built-in presets cannot go."""
        name = self.preset

        if name not in self.presets:
            self.toast(f"“{name}” is a built-in preset")
            return

        if not self.classic():
            self.ask({"title": f"Remove the preset “{name}”?",
                      "body": ["Your settings stay as they are; only the name "
                               "goes from the Preset list."],
                      "yes": "Remove", "danger": True,
                      "ok": lambda _d: self._preset_forget(name)})
            return

        if not self.ask_yes("Remove preset", f"Remove the preset “{name}”?"):
            return

        self._preset_forget(name)

    def _preset_forget(self, name: str) -> None:
        if name not in self.presets:
            return

        del self.presets[name]

        self.preset = "default"

        self.toast(f"preset removed: {name}")
        self.update()

    def put_settings(self, vals: dict) -> None:
        """Set these menu keys, the font through its own lookup."""
        vals = dict(vals)
        font = vals.pop("font_name", None)

        for key, v in vals.items():
            if self.menu_get(key) != v:
                self.menu_set(key, v)

        if font is not None and font != self.font_name:
            self.font_name = font

            self.resolve_font(online=True)
            self.layout_cache.clear()
            self.drop_pixmaps()
            self._marq.clear()

    def take_settings(self, vals: dict, title: str) -> None:
        """Show what `vals` would change, and apply the rows left ticked."""
        changed = {k: v for k, v in vals.items() if self.menu_get(k) != v}

        if not changed:
            self.toast("those settings are already yours")
            return

        rows = {}

        for name, sect in self.share_rows().items():
            for label, (key, kind, _spec) in sect.items():
                if key in changed:
                    new = ("on" if changed[key] else "off") if kind == "bool" \
                        else f"{changed[key]:g}" if kind == "num" \
                        else str(changed[key])

                    rows.setdefault(name, []).append(
                        (key, f"{label}: {self.share_text(key, kind)} → {new}"))

        self.pick_settings(
            title,
            f"These would change {len(changed)} of your settings. Untick any "
            "you want to keep as they are. Your sources, blends, player, "
            "browse, updates and storage are never touched.", rows, "Apply",
            lambda kept: self._take_kept(changed, kept))

    def _take_kept(self, changed: dict, kept: set) -> None:
        if not kept:
            return

        changed = {k: v for k, v in changed.items() if k in kept}

        self.put_settings(changed)
        self.toast(f"{len(changed)} settings taken")
        self.update()

    def _lookup_yes(self) -> None:
        self._lookup_ok = True

        try:
            self.menu_set("spotify_lookup", True)
        finally:
            self._lookup_ok = False

        self.toast("Spotify lookup on")

    def ask_spotify_lookup(self) -> bool:
        """Say what turning Spotify lookup on takes, and let them say no."""
        box = QMessageBox(self)

        box.setWindowTitle(SPOTIFY_ASK["title"])
        box.setText(SPOTIFY_ASK["body"][0] + "\n\nTurn Spotify lookup on?")
        box.setStandardButtons(QMessageBox.StandardButton.Yes
                               | QMessageBox.StandardButton.No)
        box.setDefaultButton(QMessageBox.StandardButton.No)
        return box.exec() == QMessageBox.StandardButton.Yes
