"""The card on Discord."""

from __future__ import annotations

import json
import re
import time

from PyQt6.QtCore import QRectF
from PyQt6.QtGui import QFontMetricsF

from online import discord_presence as DP, listen_along as LN
from ..defaults import DEVICE_APP, DISCORD_NOTE_ROWS
from ..song_names import SONG_KEY
from ..text_shapes import wrap_rows
from ..tuning import mono


class DiscordCard:
    """The card on Discord."""
    DISCORD_SAMPLE = {"title": "Song title", "artist": "Artist",
                      "album": "Album", "line": "The line being sung",
                      "next": "The line after it", "art": "https://",
                      "playing": True, "pos": 64.0, "length": 200.0,
                      "spotify": "sample"}

    def discord_state(self, ask: bool = False) -> dict:
        """What is playing, as discord_presence.activity reads it. `ask`:
        and go looking for the album's animated cover if it has none yet --
        only when the card is really being sent, never for the preview."""
        m = self.clock.meta

        if not m.get("title") or not self.clock.tid:
            return {}

        art = m.get("art", "")

        if self.discord_motion and self.discord_cover:
            by, album = self.record_artist(), "" if m.get("art_single") else m.get("album", "")
            key = f"{by}|{album or m.get('title', '')}"
            art = self.covers.url(key) or art

            if ask and self.our_server and art == m.get("art", ""):
                self.covers.want(key, by, album, m.get("title", ""))

        tid = self.clock.tid or ""
        pos = self.clock.position()
        line, after = self.discord_lines(pos - self.track_offset())

        return {"title": self.song_title(), "artist": self.discord_artist(),
                "album": DP.album_said(m.get("album", ""), m.get("title", ""),
                                       self.song_title()),
                "line": line, "next": after,
                "art": art,
                "playing": self.clock.status == "Playing",
                "paused_for": self.discord_pause_age(
                    tid, pos, self.clock.status == "Playing"),
                "pos": pos, "length": m.get("length", 0.0),
                "ours": self.discord_ours(),
                "player": self.discord_player_name(),
                "listen": self.listen.discord_url(),
                "spotify": tid if (re.fullmatch(r"[A-Za-z0-9]{22}", tid)
                                   and not SONG_KEY.fullmatch(tid)) else ""}

    def discord_ours(self) -> bool:
        """Whether what is followed is Mild Lyrics' own player (a radio
        station, another device over Mild Connect) or Spotify -- the card's
        "Only Mild Lyrics & Spotify" keeps every other player off it."""
        io = self.clock.io
        mine = getattr(io, "mine", None)

        if callable(mine) and mine():
            return True

        for own in ("on_air", "remote_name"):
            if getattr(type(io), own, None) is not None and getattr(io, own)():
                return True

        app = str(getattr(io, "app", DEVICE_APP) or "").lower()

        return app == "mild lyrics" or "spotify" in app

    def discord_player_name(self) -> str:
        """The followed player's short name, for the preview's "not shown"."""
        app = str(getattr(self.clock.io, "app", "") or "")

        return app[:1].upper() + app[1:]

    def discord_artist(self) -> str:
        """{artist}: "Lead (feat. Guest)" -- {title} has the credit taken out,
        so the guests are said here or nowhere."""
        by, guests = self.artist_split()

        if not by:
            return self.artist()

        return f"{by} ({guests})" if guests else by

    def discord_pause_age(self, tid: str, pos: float, playing: bool) -> float:
        """Seconds this pause has lasted; a seek or another track while
        paused starts the count again."""
        if playing:
            self._dc_pause = None

            return 0.0

        was = self._dc_pause

        if was is None or was[0] != tid or abs(was[1] - pos) > 1.0:
            self._dc_pause = was = (tid, pos, mono())

        return mono() - was[2]

    def discord_lines(self, pos: float) -> tuple[str, str]:
        """(the line being sung, the one after it), as the column shows them.

        The last line stays a few seconds past its end, as the column holds
        it, and then gives way to the gap text: an instrumental break that
        says the line before it for a minute is saying something untrue.
        """
        if not (self.synced and self.lines):
            return "", ""

        roman = self.roman == "instead"

        def said(ln) -> str:
            t = (ln.get("text_roman") if roman else "") or ln.get("text") or ""

            return " ".join(t.split())

        cur = after = None

        for ln in self.lines:
            if ln.get("dots") or ln.get("start") is None or not said(ln):
                continue

            if ln["start"] <= pos:
                if cur is None or ln["start"] >= cur["start"]:
                    cur = ln
            elif after is None or ln["start"] < after["start"]:
                after = ln

        line = ""

        if cur is not None:
            end = cur["end"] if cur.get("end") is not None else cur["start"]

            if pos <= end + DP.HOLD:
                line = said(cur)

        return line, said(after) if after is not None else ""

    def discord_cfg(self, live: bool = False) -> dict:
        """The discord_* settings; `live`, with the field being typed into
        as it reads so far -- the preview follows the typing."""
        cfg = {k: getattr(self, k) for k in DP.DEFAULTS}

        if live and self.editing and self.edit_mode in DP.TEXT_KEYS:
            cfg[self.edit_mode] = self.edit_text.strip()

        return cfg

    def discord_tick(self) -> None:
        """Hand the presence thread what Discord should show now."""
        self.listen.keep_auto(bool(self.discord and self.discord_listen and self.our_server
                                   and not self.args.no_persist))
        if not self.discord and self.presence.said() == "off":
            return

        cfg = self.discord_cfg()
        # While the TTML Editor has a sync loaded its card is the one shown:
        # both are the same application, and two cards took turns.
        act = (DP.activity(self.discord_state(ask=True), cfg)
               if self.discord and not self.link.editor_discord() else None)
        # The cover is part of the song: it can land a moment after the
        # title, or the animated one minutes after, and should not then wait
        # behind the lines' spacing. Nor should a setting just changed --
        # a button switched on, say -- or it looks as though it did nothing.
        art = ((act or {}).get("assets") or {}).get("large_image", "")
        said = json.dumps(cfg, sort_keys=True)

        self.presence.want(act, self.discord, self.discord_app,
                           f"{self.clock.tid or ''}|{art}|{said}"
                           f"|{self.listen.discord_url()}")

    def discord_preview(self) -> tuple[dict | None, dict, bool]:
        """(activity, state, whether it is the stand-in song) for the
        preview: with nothing playing, a stand-in shows the layout. The
        Listen along button shows whenever it is switched on, though it is
        only sent while sharing (see discord_listen_note)."""
        st = self.discord_state()
        sample = not st

        if sample:
            st = dict(self.DISCORD_SAMPLE)

        if not st.get("listen"):
            st["listen"] = LN.PAGE

        return DP.activity(st, self.discord_cfg(live=True)), st, sample

    def discord_listen_note(self) -> str:
        """Said under the preview while its Listen along button is a stand-in."""
        if not self.discord_listen or self.listen.discord_url():
            return ""

        return " · Listen along goes on the card only while you share"

    def discord_note(self) -> str:
        """The line under the preview: whether any of it is going out."""
        if not self.discord:
            return "Off — switch Discord status on to send this"

        said = self.presence.said()

        if said == "off":
            return "Starting…"

        if said.startswith("connected") and self.link.editor_discord():
            return "The TTML Editor's status is showing instead"

        if said.startswith("connected"):
            # Discord takes the activity whether or not it will show it, so
            # its own switch is the one thing this end cannot see.
            # Nor can it see its own buttons: Discord shows them to everybody
            # but whoever they are about, so switching one on looks to them
            # like it did nothing.
            act = self.discord_preview()[0]

            return ("Sent to Discord · not showing? Turn on Discord ▸ "
                    "Settings ▸ Activity Privacy"
                    + (" · only others see the buttons"
                       if (act or {}).get("buttons") else ""))

        return said[:1].upper() + said[1:]

    def discord_said(self, keyed: bool = True) -> str:
        """The preview as text: the classic menu's value, or -- `keyed` --
        everything the drawer's picture of it is kept against (see _dr_said):
        the note, the cover and the time bar's second as well."""
        act, _st, sample = self.discord_preview()
        shown = (["not shown"] if act is None else
                 [x for x in (act.get("details"), act.get("state")) if x])

        if not keyed:
            return " · ".join(shown) or "nothing"

        bits = [self.discord_note(), str(self.art_gen if not sample else -1),
                self.discord_listen_note(),
                ",".join(b["label"] for b in (act or {}).get("buttons") or [])]
        ts = (act or {}).get("timestamps")

        if ts:
            bits.append(str(int(time.time() - ts["start"] / 1000)))

        return " · ".join(shown + bits)

    def _paint_dr_discord(self, p, r, box: QRectF, u: float) -> None:
        act, st, sample = self.discord_preview()
        h = DP.preview_height(act, u)
        card = QRectF(box.x(), box.y(), min(box.width(), 440 * u), h)

        DP.paint_preview(p, card, act, st, self.discord_cfg(live=True),
                         None if sample else self.art_full, self.dr_font, u)

        note = self.discord_note() + (" · an example song, as nothing is "
                                      "playing" if sample else "") \
            + self.discord_listen_note()
        fnote = self.dr_font(12.5 * u, 500)
        fm = QFontMetricsF(fnote)
        y = card.bottom() + 8 * u

        for row in wrap_rows(fm, note, box.width(), DISCORD_NOTE_ROWS):
            self._dr_text(p, QRectF(box.x(), y, box.width(), fm.height() * 1.3),
                          row, fnote, self.W(0.55))
            y += fm.height() * 1.3
