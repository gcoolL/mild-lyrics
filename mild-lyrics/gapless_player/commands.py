"""What the GUI thread asks of the writer, carried out on the writer's thread."""

from __future__ import annotations

from .decode import _Song
from .tuning import NATIVE, VOL_FLOOR


class Commands:
    """One method for each command _Feed.send() takes, `_do_` and its name. A command that
    changes how songs are decoded carries (gen, pos_gen, the new value, the second to go on from)."""

    def _command(self, what: str, arg) -> bool:
        """One command carried out; False when the thread is to end."""
        if what == "quit":
            self.quit()
            return False

        getattr(self, "_do_" + what)(arg)

        return True

    def _go_on_from(self, at_s: float) -> None:
        """The song from `at_s`, decoded the new way; one that is stopped, once it plays."""
        if self.songs[0].dec is not None:
            self._restart(at_s, hold=True)
        else:
            self.songs[0].start_s = at_s

    def _next_again(self, rate: int | None) -> None:
        """The song named to follow, decoded again from its start (its silence left out)."""
        self.nxt.start(self.nxt.skip, rate, self.tempo, self.space)

    def _do_load(self, arg) -> None:
        self.gen, self.pos_gen, song = arg

        self._close()
        self._drop_all()

        self.on, self.ended, self.told, self.fixed, self.waiting = False, False, None, False, None
        self.lost, self.switching, self.switch_set = None, None, False

        if song is None:
            return

        song.start(0.0, None, self.tempo, self.space)

        self.songs, self.heard = [song], song
        song.vol = min(1.0, max(VOL_FLOOR, song.vol))
        self.R = song.vol           # its samples at 1, its volume the output's

        self._mark(song, 0.0, False)

    def _do_seek(self, arg) -> None:
        gen, self.pos_gen, at_s, n = arg

        if gen != self.gen or not self.songs:
            return

        if n > 0.0 and self.fading is not None and self.on and self.sink is not None:
            self._turn_here(at_s, n)        # two songs sound: the other is not cut off
        else:
            self._restart(at_s, hold=True)

    def _do_turn(self, arg) -> None:
        """Another song from a place in it, under a fade: (gen, pos_gen, song, second, fade s)."""
        gen, self.pos_gen, song, at_s, n = arg

        if gen != self.gen or not self.songs:
            return

        if self.nxt is not None:
            self.nxt.close()

            self.nxt = None

        self._turn(song, at_s, n)

        if not self.on or self.sink is None:    # nothing sounds: nothing to fade
            self._only(song)
            self._close()

    def _do_tempo(self, arg) -> None:
        gen, pos_gen, self.tempo, at_s = arg

        if gen == self.gen and self.songs:
            self.pos_gen = pos_gen

            if self.nxt is not None:        # decoded ahead at the old speed: again, at the new
                self._next_again(self._rate_for_new())

            self._go_on_from(at_s)

    def _do_key(self, arg) -> None:
        gen, pos_gen, key, at_s = arg

        if gen == self.gen and self.songs:
            self.pos_gen = pos_gen
            head = self.coming or (self.heard if self.heard in self.songs else self.songs[0])
            head.key = key

            self._go_on_from(at_s)

    def _do_space(self, arg) -> None:
        gen, pos_gen, self.space, at_s = arg

        if gen == self.gen and self.songs:
            self.pos_gen = pos_gen

            if self.nxt is not None:        # decoded ahead the old way: again, the new
                self._next_again(self._rate_for_new())

            self._go_on_from(at_s)

    def _do_native(self, arg) -> None:
        """The output opened again: at the song's own rate, or Qt's."""
        gen, pos_gen, on, at_s = arg
        on = bool(on) and NATIVE.usable()

        if gen == self.gen and self.songs:
            self.pos_gen = pos_gen          # also when nothing changes: the clock waits on it

        if on == self.native:
            return

        self.native, self.switching, self.switch_set = on, None, False

        if gen != self.gen or not self.songs:
            return

        if self.songs[0].dec is not None:
            self._close()

            self.fixed = False              # _open_first: at the head's rate, once decoded

            self._restart(at_s)
        else:
            self.songs[0].start_s = at_s

    def _do_fxs(self, state) -> None:
        """The enhancer's settings changed: into the chain as it runs, no restart."""
        if self.fx is not None:
            self.fx = state

            if self.chain is not None:
                self.chain.set_state(state)

    def _do_fx(self, arg) -> None:
        """The enhancer on or off: the output opened again with its chain or without. Before
        scipy is in, plain until it is (tick): closed until then, a song was silent 2.3 s at start."""
        gen, pos_gen, self.fx, at_s = arg
        self.fx_next = None

        if gen == self.gen and self.songs:
            self.pos_gen = pos_gen

            self._go_on_from(at_s)

    def _do_next(self, arg) -> None:
        """The song to follow: (gen, url or None, volume, fade s, cut s, skip s)."""
        gen, url, vol, fade, cut, skip = arg

        if gen != self.gen:
            return

        if self.nxt is not None and (url is None or self.nxt.url != url):
            self.nxt.close()

            self.nxt = None

        if url is None or (len(self.songs) > 1 and self.songs[-1].url == url):
            return                          # none, or already being written

        if self.nxt is None:
            self.nxt = _Song(url, max(VOL_FLOOR, vol))
            self.nxt.skip = skip

            self._next_again(self._rate_for_new())
        else:
            self.nxt.vol = max(VOL_FLOOR, vol)

            if abs(self.nxt.skip - skip) > 1e-3:
                self.nxt.skip = skip

                self._next_again(self._rate_for_new())

        self.nxt.fade, self.nxt.cut = max(0.0, fade), max(0.0, cut)

    def _do_play(self, _arg) -> None:
        if not self.songs:
            return

        head = self.songs[0]

        if self.ended or head.dec is None:      # played out, or stopped: from where it is
            self._restart(0.0 if self.ended else head.start_s)

        self.on, self.lost, self.again = True, None, 0.0

        if self.sink is not None:
            self._await_sound()
            self.sink.resume()
        elif self.fixed and self.songs[0].dec is not None:
            # Now, not once there is sound: an output takes 10-130 ms to start, the decoder
            # its own time, and so both run at once. Not opened, the tick tries (_open_first).
            if not self._open():
                self._no_output()

    def _do_pause(self, _arg) -> None:
        if self.hold is not None:
            self._close()                   # at the new place already: opened there when it plays

        if self.sink is not None:
            self.sink.suspend()

        self.on, self.lost = False, None

        self._mark_heard()

    def _do_stop(self, pos_gen: int) -> None:
        """Back to 0:00, nothing decoded till it plays."""
        self.pos_gen = pos_gen
        self.on, self.lost = False, None

        self._drop_fade()
        self._close()
        if not self.songs:
            return

        if self.coming is not None:
            self._only(self.coming)

        if self.heard in self.songs:
            del self.songs[:self.songs.index(self.heard)]

        for s in self.songs:
            s.close()

        del self.songs[1:]

        self.songs[0].start_s, self.songs[0].at = 0.0, None
        self.ended, self.waiting = False, None

        self._mark(self.songs[0], 0.0, False)

    def _do_device(self, _arg) -> None:
        """Another output picked: the song goes on there from where it is."""
        self.again = 0.0                    # none would open: this one is tried at once

        if not self.songs or self.sink is None:
            return

        self._mark_heard()
        self._close()
        self._restart(self.place[1])
        if self.on and not self._open():
            self._no_output()
