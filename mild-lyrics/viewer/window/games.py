"""Pitch scoring, takes, and the lyric games."""

from __future__ import annotations

import os
import pathlib
import random

import lyric_doc as SL
from sound import pitch_score as PSC
from words import lyric_game as LGM
from ..event_log import follow_log
from ..tuning import mono


class Games:
    """Pitch scoring, takes, and the lyric games."""

    # ------------------------------------------------------------ pitch scoring
    def pitch_refused(self) -> str:
        """Why your singing cannot be scored now, or "": it is judged against Sing's split vocal."""
        lp = getattr(self, "local_player", None)

        if lp is None or not getattr(self.clock.io, "mine", lambda: False)():
            return "pitch scoring works on songs Mild Lyrics plays itself"

        if not lp.sing_on:
            return "turn Sing on first (K): your singing is scored against its vocal"

        if not self.synced or not self.raw:
            return "pitch scoring needs word-timed lyrics"

        src = lp._sing_src(lp.current)

        if not src or lp.sing is None:
            return "Sing is still fetching this song: try again in a moment"

        if lp.sing.store.has(src):
            return ""

        # Not whole yet: what is split is enough, the rest is read as it lands (pitch_score.Run).
        # Asking for the whole file kept Shift+K out for the split's minutes on a CPU (2026-12-10).
        v = lp.sing.peek(src)

        if v is not None and v.failed:
            return f"Sing could not split this song: {v.failed}"

        if v is None or v.ready is None or not v.ready.any():
            return "the vocal is still being split: try again in a moment"

        return ""

    def toggle_pitch(self) -> None:
        """Shift+K: score your singing against the song's vocal; again, it stops."""
        if self.pitch is not None:
            self.stop_pitch(say=True)
            return

        why = self.pitch_refused()

        if why:
            self.toast(why)
            return

        lp = self.local_player
        src = lp._sing_src(lp.current)
        run = PSC.Run(self, src, lp.sing.store.vocal(src), voice=lp.sing.peek(src))
        why = run.start()

        if why:
            self.toast(why)
            return

        self.pitch, self._pitch_song, self._pitch_pos = run, str(self.clock.tid or ""), self.position()

        self._pitch_timer.start()
        follow_log("player", "pitch-on")
        self.toast("scoring your pitch — headphones on, or the song is heard too")

    @property
    def take_level(self) -> int:
        return self.home_take_level

    @property
    def take_shift(self) -> int:
        return self.home_take_shift

    def take_folder(self) -> pathlib.Path:
        """Where takes go: beside the downloads, so they are not among the songs."""
        d = self.homep().downloads.folder()

        return d.with_name(d.name + " takes")

    def toggle_take(self) -> None:
        """Record your singing over the band; again, it is saved."""
        if self.taker.on:
            self.taker.stop()
            self.toast("saving your take…")
            return

        why = self.taker.start()

        self.toast(why or "recording — headphones on, or the song is heard too")

        self.last_move = mono()

    def take_saved(self, got, why: str) -> None:
        if got is None:
            self.toast(f"the take was not saved: {why}")
            return

        home, at = str(pathlib.Path.home()), str(got[0].parent)

        self.toast(f"saved {got[0].name} and your voice alone, in "
                   + ("~" + at[len(home):] if at.startswith(home + os.sep) else at))
        self._dr_rev += 1

    def pitch_step(self) -> None:
        run = self.pitch

        if run is None:
            self._pitch_timer.stop()
            return

        if str(self.clock.tid or "") != self._pitch_song or self.pitch_refused():
            self.stop_pitch(say=True)
            return

        pos = self.position()

        if run.scorer is not None and pos < self._pitch_pos - 1.0:
            run.scorer.forget_after(pos - self.track_offset())     # gone back: sung again

        self._pitch_pos = pos

        run.tick()
        self.update()

    def stop_pitch(self, say: bool = False) -> None:
        run, self.pitch = self.pitch, None

        self._pitch_timer.stop()
        if run is None:
            return

        run.stop()
        if say:
            self.toast(run.summary())

        self.update()

    # ------------------------------------------------------------ lyric games
    def start_game(self) -> None:
        """Ctrl+G: pick a game and play it over this song; again, it ends."""
        if self.game is not None:
            self.end_game(say=True)
            return

        if not self.synced or not self.raw:
            self.toast("a lyric game needs timed lyrics")
            return

        if self.radio_rough():
            self.toast("a station's lyrics are not timed yet: Ctrl+R places them first")
            return

        mode, ok = self.ask_item("Lyric game", "Game:", LGM.MODES)

        if not ok:
            return

        # from the lines as fetched, before they are folded for drawing: build_lines blanks those
        base = [ln for ln in self.raw if not ln.get("credits")]
        game = LGM.Game(SL.lone_adlibs(base) if getattr(self, "lone_adlibs", False) else base, mode,
                        seed=random.randrange(1 << 30))

        if not game.total():
            self.toast(game.summary())
            return

        game.seek(self.position() - self.track_offset())

        self.game = LGM.Run(self, game, self.game_best)

        self.rebuild_lines()
        self.toast(f"{mode}: type as it is sung")

    def end_game(self, say: bool = False) -> None:
        run, self.game = self.game, None

        if run is None:
            return

        run.stop()
        if self.raw:
            self.rebuild_lines()

        g = run.g

        if say and g.total():
            m = self.clock.meta or {}
            best = (g.right > 0 and str(self.clock.tid or "") == run._song
                    and self.game_best.put(str(m.get("title") or ""), self.artist(), g.mode, g.score))

            self.toast(g.summary() + (" · your best here" if best else ""))

        self.update()
