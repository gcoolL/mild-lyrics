"""The settings on disk: where they are kept, read, written, and carried over from older versions."""

from __future__ import annotations

import json
import os
import pathlib

import lyric_sources as LS
from sound import audio_analysis as AA
from words import genius_roman as GR, saves
from .about import APP_SLUG
from .defaults import DEFAULTS, SRC_ATTR, SRC_DEFAULT, WAS_SRC
from .offset_fit import EST_RANGE, EST_REVISION
from .tuning import FPS_CAP_DEFAULT


def app_dir(kind: str) -> pathlib.Path:
    """Where this app keeps its settings ("config") or its cache, per platform:
    lyric_sources.config_root / cache_root, the one place that rule is written."""
    return LS.config_root() if kind == "config" else LS.cache_root()


def _writable(path: pathlib.Path) -> bool:
    """Whether a file can really be made in this directory, by making one and
    removing it (os.access is wrong on Windows)."""
    try:
        path.mkdir(parents=True, exist_ok=True)

        probe = path / f".mild-lyrics-{os.getpid()}"

        probe.write_text("", encoding="utf-8")
        probe.unlink()
        return True
    except OSError:
        return False


SAVE_HOME = saves.PLAYER


def save_dir(want: str) -> tuple[pathlib.Path, bool]:
    """Where a file the user asked to keep goes, and whether that is where they
    asked: --save-dir (default SAVE_HOME), else their Music folder, flagged."""
    asked = pathlib.Path(want or SAVE_HOME).expanduser()

    if _writable(asked):
        return asked, True

    home = pathlib.Path.home()

    for path in (home / "Music" / APP_SLUG, home / APP_SLUG, app_dir("cache")):
        if _writable(path):
            return path, False

    return asked, True


CONFIG = app_dir("config") / "gui.json"
INDEX = app_dir("cache") / "index.json"


# The caches kept by song: megabytes, nearly all of the file.
PER_SONG = ("est", "genius")


def _without_songs(raw: bytes) -> bytes:
    """The file with the PER_SONG caches emptied. As settings_text writes them, each ends at the
    first brace two spaces in; written any other way they are left as they are."""
    for name in PER_SONG:
        opens = b'\n  "%s": {' % name.encode()
        start = raw.find(opens + b"\n")
        end = raw.find(b"\n  }", start + 1) if start >= 0 else -1

        if end >= 0:
            raw = raw[:start] + opens + raw[end + 3:]

    return raw


def _read_config(songs: bool = True) -> dict:
    """Settings, falling back to the previous generation if the live file is gone or unreadable.
    `songs=False` leaves the PER_SONG caches empty: a tenth of the time, for whoever wants neither."""
    for path in (CONFIG, CONFIG.with_suffix(".json.bak")):
        try:
            raw = path.read_bytes()
            got = json.loads(raw if songs else _without_songs(raw))

            if isinstance(got, dict):
                return british(got)
        except Exception:
            continue

    return {}


HAND_FIX_MAX = 3        # lines corrected by hand in one song; more is an old whole-song alignment


def load_romaji() -> dict:
    """Per-track romaji corrections keyed by the original line text; old
    whole-song Genius alignments found here are dropped."""
    got = _read_config(songs=False).get("romaji") or {}

    return {tid: dict(lines) for tid, lines in got.items()
            if isinstance(lines, dict) and len(lines) <= HAND_FIX_MAX}


def load_genius() -> tuple[dict, dict]:
    """Cached Genius alignments with the matcher revision each was made by;
    older revisions are dropped and re-fetched."""
    cfg = _read_config()
    revs = cfg.get("genius_rev") or {}
    kept, kept_revs = {}, {}

    for tid, lines in (cfg.get("genius") or {}).items():
        if not isinstance(lines, dict):
            continue

        try:
            rev = int(revs.get(tid, 0))
        except Exception:
            rev = 0

        if rev == GR.REVISION:
            kept[tid], kept_revs[tid] = dict(lines), rev

    return kept, kept_revs


def load_token() -> str:
    """The Genius token lives in the settings file but never on the command
    line, where it would sit in shell history and the process list."""
    return str(_read_config(songs=False).get("genius_token") or "")


def load_offsets() -> dict:
    """Per-track corrections, adding back the `lag` an earlier version
    subtracted from them; one-shot and idempotent."""
    cfg = _read_config(songs=False)

    try:
        got = {k: float(v) for k, v in (cfg.get("offsets") or {}).items()}
    except Exception:
        return {}

    try:
        lag = float(cfg.get("lag") or 0.0)
    except Exception:
        lag = 0.0

    return {k: round(v + lag, 3) for k, v in got.items()} if lag else got


def load_est() -> dict:
    """Measured timing offsets, dropped when made by an older estimator
    revision; hand corrections untouched."""
    out = {}

    for tid, got in (_read_config().get("est") or {}).items():
        try:
            if isinstance(got, dict) and got.get("own"):        # heard from our own player's audio
                if int(got.get("rev", 0)) == AA.OFFSET_REV:
                    out[tid] = {k: got[k] for k in ("delta", "ratio", "adv", "spread", "n", "sure",
                                                    "fit", "own", "rev", "cleared") if k in got}

                continue

            if isinstance(got, dict) and int(got.get("rev", 0)) == EST_REVISION:
                out[tid] = {"delta": float(got["delta"]), "conf": float(got["conf"]),
                            "spread": float(got.get("spread", EST_RANGE * 2.0)),
                            "n": int(got.get("n", 0)), "rev": EST_REVISION}

                if got.get("cleared"):
                    out[tid]["cleared"] = True
        except Exception:
            continue

    return out


def load_settings() -> dict:
    """The saved DEFAULTS keys, carried over from however an older version kept them."""
    got = _lone_adlibs(_fps_cap(_merge_ms(_upgrade_sources(_read_config(songs=False)))))

    if "duet_colour" in got:
        got = dict(got, duet_colour=_duet_mode(got["duet_colour"]))

    if got.get("src_order"):
        got = dict(got, src_order=",".join(LS.carried(
            [n.strip() for n in str(got["src_order"]).split(",")])))

    return {k: got[k] for k in DEFAULTS if k in got}


def _duet_mode(value):
    """'off' was the duet colour's name for white before it was spelled the
    way the sung colour spells it; a saved or typed 'off' still means that."""
    return "white" if str(value or "").strip().casefold() in ("", "off") else value


def _fps_cap(got: dict) -> dict:
    """Carry a pre-setting fps cap over: an unmarked 0 becomes FPS_CAP_DEFAULT,
    anything typed stays (`fps_cap_set`)."""
    if not isinstance(got, dict) or got.get("fps_cap_set") or "fps_cap" not in got:
        return got

    try:
        was = float(got["fps_cap"])
    except (TypeError, ValueError):
        was = 0.0

    return dict(got, fps_cap=was if was > 0 else FPS_CAP_DEFAULT)


def _lone_adlibs(got: dict) -> dict:
    """Lone ad-libs default off since 1.2.2: an unmarked saved value was the
    old default, so it goes once (`lone_adlibs_set`)."""
    if not isinstance(got, dict) or got.get("lone_adlibs_set"):
        return got

    return {k: v for k, v in got.items() if k != "lone_adlibs"}


MERGE_WAS_ON = 40.0     # ms


def _merge_ms(got: dict) -> dict:
    """Carry the old fractional merge setting over as on (MERGE_WAS_ON) or off."""
    if not isinstance(got, dict) or "merge_ms" in got or "merge_splits" not in got:
        return got

    try:
        was = float(got.get("merge_splits") or 0.0)
    except (TypeError, ValueError):
        was = 0.0

    return dict(got, merge_ms=MERGE_WAS_ON if was > 0 else 0.0)


def _upgrade_sources(got: dict) -> dict:
    """Upgrade a provider-list settings file: switches carried by source, the
    order reset to default; old blend switches deliberately not carried."""
    if not isinstance(got, dict) or "src_apple" in got:
        return got

    if not any(k.startswith("src_") for k in got):
        return got

    got = dict(got)

    for name, attr in SRC_ATTR.items():
        if attr in got:
            continue

        was = [old for old, now in WAS_SRC.items() if now == name] or [name]
        marks = [bool(got[f"src_{old}"]) for old in was if f"src_{old}" in got]
        got[attr] = any(marks) if marks else DEFAULTS[attr]

    if any(n in WAS_SRC for n in str(got.get("src_order") or "").split(",")):
        got["src_order"] = ",".join(SRC_DEFAULT)

    return got


def save_settings(values: dict, offsets: dict | None = None,
                  romaji: dict | None = None, token: str | None = None,
                  genius: dict | None = None, genius_rev: dict | None = None,
                  est: dict | None = None) -> bool:
    """The settings file written, whole or not at all, the one before kept as .bak; True once it is."""
    try:
        CONFIG.parent.mkdir(parents=True, exist_ok=True)

        if offsets is not None:
            values = dict(values, offsets={k: float(v) for k, v in offsets.items()
                                           if v is not None})

        if est is not None:
            values = dict(values, est=est)

        if romaji is not None:
            values = dict(values, romaji={k: v for k, v in romaji.items() if v})

        if genius is not None:
            values = dict(values, genius={k: v for k, v in genius.items() if v})

        if genius_rev is not None:
            values = dict(values, genius_rev=dict(genius_rev))

        if token is not None:
            values = dict(values, genius_token=token)

        text, new = settings_text(values), CONFIG.with_suffix(".json.new")

        new.write_text(text, encoding="utf-8", newline="\n")      # as _without_songs looks for it

        if CONFIG.exists():
            try:
                CONFIG.replace(CONFIG.with_suffix(".json.bak"))
            except Exception:
                pass

        try:
            new.replace(CONFIG)
        except OSError:                     # held open by something (Windows)
            CONFIG.write_text(text, encoding="utf-8", newline="\n")

        return True
    except Exception:
        return False


_song_text: dict = {}           # PER_SONG name -> {song: (its value, that as JSON)}
SONGS_AT_ONCE = 400             # encoded in one go at the first save


def settings_text(values: dict) -> str:
    """json.dumps(values, indent=2), letter for letter. The PER_SONG caches keep each song's text:
    encoding them whole stopped the window for 30ms at every save."""
    parts = [_songs_text(name, value) if name in PER_SONG and _by_song(value)
             else json.dumps({name: value}, indent=2)[2:-2]
             for name, value in values.items()]

    return "{\n" + ",\n".join(parts) + "\n}" if parts else "{}"


def _by_song(value) -> bool:
    """Whether this is {song: {...}} with something in it."""
    return (isinstance(value, dict) and bool(value)
            and all(isinstance(song, str) and isinstance(kept, dict) for song, kept in value.items()))


def _songs_text(name: str, songs: dict) -> str:
    """One PER_SONG cache's part of the file; only songs that changed since the last are encoded."""
    was, now = _song_text.get(name), {}

    if was is None:
        was = _encoded_together(songs)

    for song, value in songs.items():
        had = was.get(song)

        if had is None or had[0] != value:
            had = (dict(value), json.dumps({song: value}, indent=2)[2:-2].replace("\n", "\n  "))

        now[song] = had

    _song_text[name] = now

    return (f"  {json.dumps(name)}: {{\n  " + ",\n  ".join(text for _value, text in now.values())
            + "\n  }")


def _encoded_together(songs: dict) -> dict:
    """{song: (its value, that as JSON)} for the first save: many songs in one call, cut apart.
    Songs whose own text holds the mark they are cut at are left out, for _songs_text to do alone."""
    out: dict = {}
    rows = list(songs.items())

    for at in range(0, len(rows), SONGS_AT_ONCE):
        some = rows[at:at + SONGS_AT_ONCE]
        texts = json.dumps(dict(some), indent=2)[4:-2].replace("\n", "\n  ").split(',\n    "')

        if len(texts) == len(some):
            for n, ((song, value), text) in enumerate(zip(some, texts)):
                out[song] = (dict(value), ('  "' if n else "  ") + text)

    return out


# Settings saved under an American spelling before they were renamed: the
# key it was kept under, and values that were written the old way. Read
# wherever settings come in -- the settings file, presets, shared text and
# the command line -- so nothing kept from before is lost.
OLD_KEYS = {"sung_color": "sung_colour", "duet_color": "duet_colour",
            "mesh_colors": "mesh_colours"}
OLD_VALUES = {"center": "centre"}


def british(vals: dict) -> dict:
    """Settings with any old American key or value moved to its new name.

    A key already under its new name wins over its old one."""
    out = {}

    for k, v in vals.items():
        if k in OLD_KEYS:
            if OLD_KEYS[k] in vals:
                continue

            k = OLD_KEYS[k]

        if isinstance(v, str):
            v = OLD_VALUES.get(v, v)
        elif isinstance(v, dict) and k == "presets":
            v = {n: british(p) if isinstance(p, dict) else p
                 for n, p in v.items()}

        out[k] = v

    return out
