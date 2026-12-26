"""Spotify through its debug port: the exact clock, and what Spicetify can do."""

from __future__ import annotations

import math
import sys
import threading
import time

from ..artwork import art_url
from ..event_log import follow_log
from ..programs import _linux_spotify_env, connect
from ..tuning import mono, STALE_HOLD

ENGINE_WAIT_MS = 400

# MPRIS LoopStatus, and the step the repeat button takes from each.
MPRIS_REPEAT = {"None": "off", "Playlist": "all", "Track": "one"}
MPRIS_REPEAT_NEXT = {"None": "Playlist", "Playlist": "Track", "Track": "None"}

BEAT_WAIT_MS = 12000
ENGINE_TAU, ENGINE_SNAP = 0.30, 0.50    # seconds the engine's jitter is smoothed over; further off is a jump
ENGINE_TRUST = 3                        # readings a stuck engine has to move in again to be believed
ENGINE_HOLD_GAP = 1.0                   # a missed engine reading is carried while the control clock is this near

JS_STATE = """(async () => {
  const P = Spicetify && Spicetify.Player;
  if (!P) return null;
  const d = P.data || {};
  const it = d.item || d.track || {};
  const al = it.album || {};
  const imgs = al.images || [];
  // Two clocks, every reading. `ctl` is the control state -- what the player
  // has PUBLISHED about itself, extrapolated from its own timestamp. `engine`
  // is the playback engine's own position, which is the one the audio comes
  // out of. They agree until a track hands over to the next one; see
  // CdpTransport._pick for which is used and why. `ctl` is read after the
  // engine's await, at `sampled_at`, so a slow answer is not dated early.
  // Whether SPOTIFY calls this track explicit. It is the one flag anywhere in
  // this program that names the recording rather than the song: a clean edit
  // and the master it was cut from are two different tracks with two different
  // ids, and this is the id the player has open. Spotify has moved it about
  // between client versions -- a boolean on the item, a "true"/"false" string
  // in the legacy metadata bag -- so all the spellings are read and anything
  // unrecognised comes back null, which means "no answer" and never "clean".
  const md = it.metadata || {};
  let explicit = null;
  for (const v of [it.isExplicit, it.explicit, md.is_explicit, md.explicit]) {
    if (v === true || v === "true" || v === 1 || v === "1") { explicit = true; break; }
    if (v === false || v === "false" || v === 0 || v === "0") { explicit = false; break; }
  }
  let engine = null, engineAt = null, engineRate = 1;
  try {
    const PA = Spicetify.Platform;
    // Only where playback is HERE. On a Connect device the engine is on the
    // other machine and there is nothing local to ask; the control state is
    // all there is, and is right, because the lag this exists for is between
    // a clock and a speaker that are in the same process.
    if (PA && PA.PlaybackAPI && PA.PlaybackAPI._isLocal
        && PA.PlayerAPI && PA.PlayerAPI._contextPlayer
        && PA.PlayerAPI._contextPlayer.getPositionState) {
      const got = await Promise.race([
        PA.PlayerAPI._contextPlayer.getPositionState({}),
        new Promise(r => setTimeout(() => r(null), %d))]);
      if (got && got.position != null) {
        engine = Number(got.position) / 1000;
        engineAt = Number(got.timestamp) / 1000;
        engineRate = Number(got.playbackSpeed ?? 1);
      }
    }
  } catch (e) { engine = null; }
  // Who the RECORD is by, which is not always the track's first artist: a
  // collaboration on somebody's album, a compilation. The animated cover
  // belongs to the record, so this is the name it is looked up under.
  const alArtist = md.album_artist_name
    || ((al.artists || [])[0] || {}).name || "";
  // For the lyrics page's controls: shuffle, repeat (0 off, 1 the list, 2
  // the song) and the heart. Absent on an old client: null, no button.
  let shuffle = null, repeat = null, heart = null;
  try { shuffle = P.getShuffle ? !!P.getShuffle() : null; } catch (e) {}
  try { repeat = P.getRepeat ? Number(P.getRepeat()) : null; } catch (e) {}
  try { heart = P.getHeart ? !!P.getHeart() : null; } catch (e) {}
  return {
    uri: it.uri || "",
    title: it.name || "",
    artist: (it.artists || []).map(a => a && a.name).filter(Boolean).join(", "),
    album: al.name || "",
    album_artist: alArtist,
    art: (imgs[imgs.length - 1] || {}).url || (imgs[0] || {}).url || "",
    length: ((it.duration || {}).milliseconds
             || (it.duration || {}).totalMilliseconds || 0) / 1000,
    explicit: explicit,
    ctl: (P.getProgress ? P.getProgress() : 0) / 1000,
    sampled_at: Date.now() / 1000,
    engine: engine,
    engine_at: engineAt,
    engine_rate: engineRate,
    playing: P.isPlaying ? !!P.isPlaying() : false,
    stamp: Number(d.timestamp || 0),
    shuffle: shuffle, repeat: repeat, heart: heart,
    volume: P.getVolume ? P.getVolume() : null};
})()""" % ENGINE_WAIT_MS


class CdpTransport:
    """Spotify over its own debug port (the only way on Windows); only the lazy
    connect is locked."""

    # Spicetify.Player.getRepeat(): 0 off, 1 the context, 2 the track; toggleRepeat steps 0 -> 1 -> 2 -> 0.
    REPEAT = {0: "off", 1: "all", 2: "one"}

    name = "Spotify"
    HAS_VOLUME = True

    _env_said = False           # the spotify-env row: once a run
    _bare = 0                   # readings with a uri and no title

    def __init__(self, port: int) -> None:
        self.port = port
        self.cdp = None
        self._dial = threading.Lock()
        self.source = "engine"
        self._eng_pos: float | None = None
        self._eng_at = 0.0
        self._eng_moved = 0
        self._eng_lazy = False
        self._eng_lock = threading.Lock()
        self._eng_show: float | None = None
        self._eng_show_at = 0.0
        self._eng_tid: str | None = None
        self._eng_paused = False

    def usable(self) -> bool:
        try:
            self._conn()
            return True
        except Exception:
            return False

    def _conn(self):
        with self._dial:
            if self.cdp is None:
                self.cdp = connect(self.port)

                if not CdpTransport._env_said:
                    CdpTransport._env_said = True

                    self._say_env(self.cdp)

            return self.cdp

    @staticmethod
    def _say_env(cdp) -> None:
        """One follow.log row on the Spotify behind the port, for timing reports:
        its version, and on Linux whether it is the Flatpak or the Snap and what
        the sound goes to. The page is asked here, on the connecting thread (one
        evaluate at a time on the socket); the rest on a thread of its own."""
        said: dict = {}

        try:
            got = cdp.evaluate("(() => ({v: (window.Spicetify && Spicetify.Platform"
                               " && Spicetify.Platform.version) || null,"
                               " ua: navigator.userAgent}))()")

            if isinstance(got, dict):
                said = {"version": got.get("v"), "ua": got.get("ua")}
        except Exception as e:                              # noqa: BLE001
            said = {"version_error": repr(e)[:120]}

        def rest() -> None:
            if sys.platform.startswith("linux"):
                said.update(_linux_spotify_env())

            follow_log("player", "spotify-env", **said)

        threading.Thread(target=rest, name="spotify-env", daemon=True).start()

    def drop(self) -> None:
        with self._dial:
            cdp, self.cdp = self.cdp, None

        try:
            if cdp:
                cdp.close()
        except Exception:
            pass

    def _smooth(self, raw: float, at: float, tid: str | None,
                playing: bool) -> float:
        """The engine's position smoothed: a 1x clock pulled toward each
        reading (see ENGINE_TAU), re-anchored on a new song, while paused,
        and at the first reading after it (its step there is the sound's own)."""
        if self._eng_paused or not playing:
            self._eng_paused = not playing
            self._eng_show, self._eng_show_at, self._eng_tid = raw, at, tid

            return raw

        if self._eng_show is None or tid != self._eng_tid:
            self._eng_show, self._eng_show_at, self._eng_tid = raw, at, tid

            return raw

        elapsed = max(0.0, at - self._eng_show_at)
        show = self._eng_show + elapsed
        err = raw - show

        if abs(err) > ENGINE_SNAP:
            show = raw
        else:
            show += err * (1.0 - math.exp(-elapsed / ENGINE_TAU))

        self._eng_show, self._eng_show_at = show, at

        return show

    def _pick(self, engine: float | None, control: float, playing: bool,
              at: float, tid: str | None = None) -> float:
        """Which of the player's two clocks to believe: the engine's, falling
        back to the control state when it is gone or stuck past STALE_HOLD."""
        with self._eng_lock:
            if engine is None:
                # One missed engine reading (a timeout on a busy renderer) is
                # carried on the engine's clock rather than swapped for the
                # control one, which sits a latency away: flipping between
                # them is what shook the words after a seek. Only while the
                # control clock agrees, so a real jump still lands at once.
                if (playing and self._eng_pos is not None
                        and not self._eng_lazy and tid == self._eng_tid
                        and self._eng_show is not None
                        and at - self._eng_at <= STALE_HOLD):
                    show = self._eng_show + max(0.0, at - self._eng_show_at)

                    if abs(control - show) <= ENGINE_HOLD_GAP:
                        self.source = "engine"

                        return show

                self._eng_pos = None
                self.source = "control"

                return control

            moved = engine != self._eng_pos

            if moved or not playing:
                self._eng_pos, self._eng_at = engine, at

            if playing:
                self._eng_moved = self._eng_moved + 1 if moved else 0

            if playing and at - self._eng_at > STALE_HOLD:
                self._eng_lazy = True
                self.source = "control"

                return control

            if self._eng_lazy and playing:
                if self._eng_moved < ENGINE_TRUST:
                    self.source = "control"

                    return control

                self._eng_lazy = False

            self.source = "engine"

            return self._smooth(engine, at, tid, playing)

    def read(self, want_volume: bool) -> dict:
        """A position dated by the page's own clock (`sampled_at`), not by the
        round trip; see the 2026-10-26 note."""
        began = mono()
        got = self._conn().evaluate(JS_STATE)
        ended, wall = mono(), time.time()
        # Runtime.evaluate can spend seconds waiting in Spotify's renderer.
        # The sample belongs to its JS timestamp, not the request midpoint.
        sampled = got.get("sampled_at") if isinstance(got, dict) else None
        at = (max(began, min(ended, ended - (wall - float(sampled))))
              if sampled is not None else began + (ended - began) / 2)

        if not isinstance(got, dict) or not got.get("uri"):
            raise RuntimeError("no player state")

        if not str(got.get("title") or "").strip():
            self._bare += 1

            if self._bare <= 3 or self._bare % 100 == 0:
                print(f"[player state with a uri and no title: "
                      f"{got.get('uri')!r} ({self._bare})]", file=sys.stderr, flush=True)

        vol = got.get("volume") if want_volume else None
        eng = got.get("engine")
        # The engine stamps its position on mono()'s clock (Linux and Windows);
        # carry it to `at`. A stamp that cannot be ours is ignored.
        eng_at = got.get("engine_at")
        since = stamp_age = stamp_ok = None
        # "Playing" at rate 0: Spotify is still buffering a resume or seek, the sound is not back.
        stalled = (bool(got.get("playing")) and eng is not None
                   and float(got.get("engine_rate", 1.0)) == 0.0)

        if eng is not None and eng_at is not None:
            age = stamp_age = at - float(eng_at)
            stamp_ok = -0.05 <= age <= max(STALE_HOLD, float(got.get("length") or 0.0))

            if stamp_ok:
                eng = float(eng) + max(0.0, age) * float(got.get("engine_rate", 1.0))

                if got.get("playing") and not stalled:
                    since = max(0.0, age)       # how long the engine says it has run from its stamp

        tid = (got.get("uri") or "").split(":")[-1] or None

        return {
            "tid": tid,
            "status": "Playing" if got.get("playing") else "Paused",
            "pos": self._pick(None if eng is None else float(eng),
                              float(got.get("ctl") or 0.0),
                              bool(got.get("playing")) and not stalled, at, tid),
            "at": at,
            "source": self.source,
            "since": since if self.source == "engine" else None,
            "held": stalled and self.source == "engine",
            "stamp": float(got.get("stamp") or 0.0) / 1000.0,
            # For follow.log (Clock._apply): the engine's own stamp, and whether it was taken.
            "stamp_age": None if stamp_age is None else round(stamp_age, 4),
            "stamp_ok": stamp_ok,
            "engine_at": eng_at,
            "volume": None if vol is None else float(vol),
            "shuffle": None if got.get("shuffle") is None else bool(got["shuffle"]),
            "repeat": self.REPEAT.get(got.get("repeat")),
            "liked": None if got.get("heart") is None else bool(got["heart"]),
            "meta": {
                "title": got.get("title") or "",
                "artist": got.get("artist") or "",
                "album": got.get("album") or "",
                "album_artist": got.get("album_artist") or "",
                "art": art_url(got.get("art") or ""),
                "length": float(got.get("length") or 0.0),
                "explicit": (None if got.get("explicit") is None
                             else bool(got["explicit"])),
            },
        }

    def seek(self, seconds: float) -> None:
        self._conn().evaluate(f"Spicetify.Player.seek({round(max(0.0, seconds) * 1000)})")

    def set_volume(self, v: float) -> None:
        self._conn().evaluate(f"Spicetify.Player.setVolume({max(0.0, min(1.0, v))})")

    def command(self, name: str) -> None:
        js = {"PlayPause": "togglePlay", "Next": "next", "Previous": "back",
              "Shuffle": "toggleShuffle", "Repeat": "toggleRepeat"}.get(name)

        if js:
            self._conn().evaluate(f"Spicetify.Player.{js}()")

    def quiet(self) -> list:
        """SessionTransport.quiet, over the port; nothing where it is not connected."""
        if self.cdp is None:
            return []

        got = self._conn().evaluate("(() => { if (!Spicetify.Player.isPlaying()) return false;"
                                    " Spicetify.Player.pause(); return true; })()")

        return ["spotify"] if got else []

    def quiet_all(self) -> list:
        return self.quiet()
