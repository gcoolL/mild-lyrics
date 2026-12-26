"""Songs named by their sound."""

from __future__ import annotations

from music import recognise as RC
from sound import live_audio as LV
from ..event_log import follow_log
from ..song_names import SONG_KEY
from ..tuning import mono


class Recognising:
    """Songs named by their sound."""

    def recog_step(self) -> None:
        """Whether the ear should listen to the followed player, and whether it may ask."""
        c, ear = self.clock, self.ear
        key = c.raw_key
        rough = getattr(self, "radio_rough", lambda: False)()

        if rough != self._radio_rough:
            self._radio_rough = rough               # placed by sound, or a new title: timed, or not yet

            if self.raw:
                self.rebuild_lines()

                self.synced = any(ln["start"] is not None for ln in self.lines)

        hand = mono() < self._recog_hand
        mine = getattr(c.io, "mine", lambda: False)()
        theirs = key is not None and (key[1] is None or bool(SONG_KEY.fullmatch(str(key[1]))))

        if not (self.recognise or hand) or mine or not theirs or self.live_shown():
            self._recog_listen, ear.want = False, None

            if c.named is not None and (mine or key != c.named.get("for")):
                c.named = None

            return

        if key != self._recog_key:
            self._recog_key, self._recog_tried, self._recog_bad = key, False, False
            c.named = None

        if not self._recog_bad:
            self._recog_bad = (not key[2] or not key[3] or bool((c.meta or {}).get("radio"))
                               or (c.named is None and self.searched() and not self.lines))

        length = float((c.meta or {}).get("length") or 0.0)
        stream = c.named["stream"] if c.named else not 0 < length < RC.STREAM
        again = self._recog_tried and ear.fresh and stream     # a stream's next song, after a gap
        self._recog_listen = c.status == "Playing" and (hand or self._recog_bad)

        if not self._recog_listen:
            ear.want = None
        elif hand or not self._recog_tried or again:
            ear.hand, ear.want = hand, key
        else:
            ear.want = None

    def radio_rough(self) -> bool:
        """A station's song not yet placed by sound: its title says which song, never where in it,
        so its lyrics are shown untimed until Shazam hears the place."""
        c = self.clock

        return bool((c.meta or {}).get("radio")) and not (c.named and "shift" in c.named)

    def recognise_now(self) -> None:
        """Asked for by hand: listen for the next ten seconds and name what plays."""
        c = self.clock

        if getattr(c.io, "mine", lambda: False)() or c.raw_key is None or not (
                c.raw_key[1] is None or SONG_KEY.fullmatch(str(c.raw_key[1]))):
            self.toast("this player says what it is playing")
            return

        why = LV.can_hear()

        if c.status != "Playing" or why:
            self.toast(f"cannot listen: {why}" if why else "nothing is playing to listen to")
            return

        if not self.agreed("sound", self.recognise_now):
            return

        self._recog_hand = mono() + RC.TAKE + 12.0

        self.toast("listening…")
        self.recog_step()

    def on_named(self, want, got, why: str) -> None:
        """The ear's answer about the card `want`: the clock wears the name from its next reading."""
        hand, self._recog_hand = mono() < self._recog_hand, 0.0

        if want != self._recog_key or want != self.clock.raw_key:
            return                                  # the player moved on while it was asked

        first, self._recog_tried = not self._recog_tried, True

        follow_log("player", "recognised", found=bool(got), why=why, hand=hand,
                   title=(got or {}).get("title", ""), artist=(got or {}).get("artist", ""),
                   isrc=(got or {}).get("isrc", ""))
        if not got:
            if hand or (first and why):
                self.toast(why or "Shazam does not know this one")

            return

        c = self.clock
        length = float((c.meta or {}).get("length") or 0.0)
        named = {"for": want, "title": got["title"], "artist": got["artist"], "isrc": got.get("isrc", ""),
                 "stream": c.named["stream"] if c.named else not 0 < length < RC.STREAM}

        with c.lock:                                # where the player was when the sample began
            shift = float((c.named or {}).get("shift") or 0.0)
            at_began = c._raw - shift + (got["began"] - c._at if c.status == "Playing" else 0.0)

        shift = got["offset"] - at_began

        if named["stream"] or abs(shift) > RC.OFF_BY:   # a stream has no time line; a video's may not be the song's
            named["shift"] = shift

        c.named = named

        self.toast(f"recognised by sound: {got['title']} · {got['artist']}")
