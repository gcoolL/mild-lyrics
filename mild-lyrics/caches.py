#!/usr/bin/env python3
"""What this app has left on the disk, and how to get rid of it.
All of it is derived except the `keep` entries. No Qt here.
Run: python3 caches.py [--clear KEY] [--everything] [--forget]"""

from __future__ import annotations

import argparse
import functools
import os
import pathlib
import shutil
import sys

_HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(p) for p in (_HERE, _HERE.parent) if str(p) not in sys.path]

import lyric_sources as LS  # noqa: E402


def _audio_dir() -> pathlib.Path:
    """Where fetched songs actually live: asked of the module that puts them
    there once it is loaded, and the same path it would say otherwise --
    importing it just to ask cost 3.6MB at startup (2026-10-17)."""
    LA = sys.modules.get("music.local_align")

    try:
        if LA is not None:
            return pathlib.Path(LA.AUDIO_DIR)
    except Exception:
        pass

    return _HERE.parent / "fetched"


def entries() -> list[dict]:
    """Every cache this app writes, whether or not it exists yet."""
    root = LS.cache_root()
    rows = [
        dict(key="sources", label="Lyric lookups", path=root / "sources",
             note="Saved answers from lyric sources."),
        dict(key="spicy", label="Spicy Lyrics", path=root / "spicy",
             note="Saved Spicy Lyrics answers. Also used by search."),
        dict(key="art", label="Album art", path=root / "art",
             note=""),
        dict(key="waves", label="Seek bar waveforms", path=root / "home" / "waves",
             note=""),
        dict(key="sing", label="Sing", path=root / "home" / "sing",
             note="The vocals found in songs sung over, and the 30 MB model that finds them."),
        dict(key="motion", label="Animated covers", path=root / "motion",
             note="Usually the largest cache."),
        dict(key="fonts", label="Downloaded fonts", path=root / "fonts",
             note=""),
        dict(key="editor-history", label="Editor backups",
             path=root / "editor-history", keep=True,
             note="Copies of files before they were overwritten."),
        dict(key="index", label="Track index", path=root / "index.json",
             note=""),
        dict(key="tracks", label="Cached track list", path=root / "tracks.json",
             note=""),
        dict(key="pins", label="Pinned audio sources", path=root / "sources.json",
             keep=True,
             note="Which audio each alignment was made against."),
        dict(key="offsets", label="Measured offsets", path=root / "offsets.json",
             note=""),
        dict(key="audio", label="Fetched audio", path=_audio_dir(),
             note="Downloaded songs. Capped at 8 GB."),
        dict(key="eval-jar", label="Blend measurements", path=root / "eval-jar",
             note="Test data from eval_blends.py."),
    ]

    return rows


def cache_dir() -> pathlib.Path:
    """Where all of it lives, for anything that wants to say so."""
    return LS.cache_root()


CONFIG, GENIUS_KEY = LS.GENIUS_CONFIG, LS.GENIUS_KEY


def _config_files() -> tuple[pathlib.Path, ...]:
    """The settings file and the backup generation behind it (gui.json.bak),
    since a token left in either is still on the disk."""
    live = LS.config_root() / CONFIG

    return (live, live.with_suffix(".json.bak"))


_TOKENS: dict = {}


@functools.lru_cache(maxsize=4)
def _token_at(key: str):
    """A top-level string or null under key, as JSON text."""
    import re

    return re.compile(r'"%s"\s*:\s*("(?:[^"\\]|\\.)*"|null)' % re.escape(key))


def _token_in(path: pathlib.Path) -> str:
    """The Genius token a settings file holds, re-read only when the file
    changed. Raises where the file is missing, or is in doubt and does not parse."""
    import json

    st = path.stat()
    stamp = (st.st_mtime_ns, st.st_size)
    hit = _TOKENS.get(path)

    if hit is not None and hit[0] == stamp:
        return hit[1]

    text = path.read_text(encoding="utf-8")
    seen = text.count(f'"{GENIUS_KEY}"')    # settings run to MBs: parse only when unsure
    found = _token_at(GENIUS_KEY).findall(text) if seen == 1 else ()

    if seen == 0:
        got = ""
    elif len(found) == 1:
        got = str(json.loads(found[0]) or "")
    else:
        got = str((json.loads(text) or {}).get(GENIUS_KEY) or "")

    _TOKENS[path] = (stamp, got)

    return got


def credentials() -> list[dict]:
    """What this copy holds that identifies somebody: the Genius token, a
    Spicy key an older version kept, the Apple key. None is ever in the
    program files."""
    cfg, token = _config_files()[0], ""

    for path in _config_files():
        try:
            got = _token_in(path)
        except Exception:
            continue

        if got:
            token, cfg = got, path

            break

    spicy = LS.SPICY_KEY_FILE
    apple = cache_dir() / "apple-token.json"
    fm = LS.config_root() / "lastfm.json"

    return [
        dict(key="genius", label="Genius API token", path=cfg,
             present=bool(token),
             note=""),
        dict(key="spicy", label="Spicy Lyrics key (an older version's)", path=spicy,
             present=spicy.exists(),
             note=""),
        dict(key="spicy_relay", label="Spicy Lyrics relay pass",
             path=LS.SPICY_RELAY_PASS, present=LS.SPICY_RELAY_PASS.exists(),
             note="Lets Mild Lyrics ask Spicy Lyrics for an hour."),
        dict(key="spotify_session", label="Spotify session token",
             path=LS.SPOTIFY_SESSION, present=LS.SPOTIFY_SESSION.exists(),
             note="From your Spotify app, for Spotify lookup."),
        dict(key="apple", label="Apple Music key", path=apple,
             present=apple.exists(),
             note=""),
        dict(key="lastfm", label="Last.fm session", path=fm, present=fm.exists(),
             note=""),
    ]


def forget() -> tuple[int, list[str]]:
    """Drop every stored credential; returns (how many, what happened). The
    Genius token is removed from the settings, not the whole file."""
    import json

    gone, said = 0, []

    for cfg in _config_files():
        try:
            got = json.loads(cfg.read_text(encoding="utf-8"))

            if got.get(GENIUS_KEY):
                got[GENIUS_KEY] = ""
                part = cfg.with_name(cfg.name + ".forget")

                try:                # put in place whole: a stop midway must not cost the settings
                    part.write_text(json.dumps(got, indent=1), encoding="utf-8")
                    part.replace(cfg)
                finally:
                    part.unlink(missing_ok=True)

                gone += 1
                said.append(f"Genius access token cleared from {cfg.name}")
        except FileNotFoundError:
            continue
        except Exception as exc:                         # noqa: BLE001
            said.append(f"could not clear the Genius access token in {cfg.name}: {exc}")

    LS.spicy_relay_drop()
    for path, label in ((LS.SPICY_KEY_FILE, "Spicy Lyrics key (an older version's)"),
                        (LS.SPICY_RELAY_PASS, "Spicy Lyrics relay pass"),
                        (LS.SPOTIFY_SESSION, "Spotify session token"),
                        (LS.config_root() / "lastfm.json", "Last.fm session"),
                        (cache_dir() / "apple-token.json", "Apple Music key"),
                        (cache_dir() / "musixmatch-token.json",
                         "Musixmatch app token (an older version's)")):
        if not path.exists():
            continue

        try:
            path.unlink()
            gone += 1
            said.append(f"{label} forgotten")
        except Exception as exc:                         # noqa: BLE001
            said.append(f"could not forget the {label}: {exc}")

    if not said:
        said.append("nothing stored to forget")

    return gone, said


def measure(path: pathlib.Path) -> tuple[int, int]:
    """(bytes, files) under a directory, or for one file, in one walk. Never
    raises; counts the way os.walk does."""
    try:
        if path.is_file():
            return path.stat().st_size, 1

        if not path.is_dir():
            return 0, 0
    except OSError:
        return 0, 0

    total = n = 0
    todo = [str(path)]

    while todo:
        try:
            it = os.scandir(todo.pop())
        except OSError:
            continue

        with it:
            for entry in it:
                try:
                    is_dir = entry.is_dir()
                except OSError:
                    is_dir = False

                if is_dir:
                    if not entry.is_symlink():
                        todo.append(entry.path)

                    continue

                n += 1
                try:
                    total += entry.stat().st_size
                except OSError:
                    pass

    return total, n


def size(path: pathlib.Path) -> int:
    """Bytes on disk, walking a directory or stat-ing a file. Never raises."""
    return measure(path)[0]


def human(n: int) -> str:
    """A size somebody can read at a glance. 0 is spelled out as empty."""
    if n <= 0:
        return "empty"

    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"

        n /= 1024.0

    return f"{n:.1f} TB"


def survey() -> list[dict]:
    """Every cache with its size and file count filled in, largest first."""
    rows = []

    for row in entries():
        got = dict(row)
        got["bytes"], got["files"] = measure(row["path"])
        got["exists"] = row["path"].exists()
        got["human"] = human(got["bytes"])

        rows.append(got)

    return sorted(rows, key=lambda r: -r["bytes"])


_MEMO: dict = {}
_CLEARED = [0]      # how many clears have ended


def sizes(refresh: bool = False) -> dict:
    """key -> its surveyed row, computed once and kept until asked again.

    A survey stats tens of thousands of files. The player draws its menu many
    times a second and one of the rows is a size, so the walk happens when
    the menu opens and when something is cleared -- not on the way past.
    """
    if refresh or not _MEMO:
        while True:
            was = _CLEARED[0]
            got = {r["key"]: r for r in survey()}

            if was == _CLEARED[0]:      # nothing was cleared under the walk
                break

        _MEMO.clear()
        _MEMO.update(got)

    return _MEMO


_WALKING: list = []


def sizes_later(done) -> dict | None:
    """The memo once a survey has finished; else one starts on a thread, done() runs there
    when it lands, and None comes back. Keeps the walk (seconds on a cold disk) off the GUI."""
    if _MEMO:
        return dict(_MEMO)

    if _WALKING:
        return None

    _WALKING.append(1)

    def walk():
        try:
            sizes()
        except Exception:                                # noqa: BLE001
            pass
        finally:
            _WALKING.clear()
            done()

    import threading

    threading.Thread(target=walk, daemon=True, name="cache-survey").start()
    return None


def clear(key: str) -> tuple[bool, int, str]:
    """Remove one cache by key. Returns (did anything, bytes freed, what).

    Never raises: a cache that will not delete is not a reason to take the
    window down with it, and the message is what the caller shows.
    """
    row = next((r for r in entries() if r["key"] == key), None)

    if row is None:
        return False, 0, f"no cache called {key!r}"

    path = row["path"]

    if not path.exists():
        return False, 0, f"{row['label']} was already empty"

    freed = size(path)

    try:
        if path.is_dir():
            shutil.rmtree(path)
        else:
            path.unlink()
    except Exception as exc:                             # noqa: BLE001
        return False, 0, f"could not clear {row['label']}: {exc}"

    _CLEARED[0] += 1
    _MEMO.clear()

    return True, freed, f"cleared {row['label']} — {human(freed)} freed"


def clear_all(include_kept: bool = False) -> tuple[int, list[str]]:
    """Clear the ordinary caches. The `keep` ones only when asked for."""
    freed, said = 0, []

    for row in entries():
        if row.get("keep") and not include_kept:
            continue

        ok, got, why = clear(row["key"])

        if ok:
            freed += got
            said.append(why)

    return freed, said


_CLEARING: list = []


def clearing(which: str) -> bool:
    """Is this cache ("*": any of them) being cleared by clear_later now?"""
    return bool(_CLEARING) and (which == "*" or bool({which, "*"} & set(_CLEARING)))


def clear_later(which: str, done) -> bool:
    """clear(which), or clear_all() for "*", on a thread: gigabytes take seconds. done(what to
    say) runs there once the sizes are counted again. False: that one is being cleared already."""
    if clearing(which):
        return False

    _CLEARING.append(which)

    def work():
        why = "could not clear it"

        try:
            if which == "*":
                freed, said = clear_all(include_kept=False)
                why = f"{human(freed)} freed" if said else "the caches were already empty"
            else:
                _ok, _freed, why = clear(which)

            sizes(refresh=True)
        except Exception:                                # noqa: BLE001
            pass
        finally:
            _CLEARING.remove(which)
            done(why)

    import threading

    threading.Thread(target=work, daemon=True, name="cache-clear").start()
    return True


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])

    ap.add_argument("--clear", metavar="KEY",
                    help="clear one cache by key, or 'all'")
    ap.add_argument("--everything", action="store_true",
                    help="with --clear all, include the kept ones too")
    ap.add_argument("--forget", action="store_true",
                    help="drop every stored credential")

    args = ap.parse_args()

    if args.forget:
        _n, said = forget()

        for line in said:
            print(line)

        return 0

    if args.clear:
        if args.clear == "all":
            freed, said = clear_all(args.everything)

            for line in said:
                print(line)

            print(f"\n{human(freed)} freed")
            return 0

        ok, freed, why = clear(args.clear)

        print(why)
        return 0 if ok else 1

    rows = survey()

    print(f"Cache  {LS.cache_root()}\n")
    for row in rows:
        mark = "*" if row.get("keep") else " "
        files = (f"{row['files']:>6} file{'s' if row['files'] != 1 else ' '}"
                 if row["files"] else "            ")

        print(f" {mark} {row['key']:<14} {row['human']:>10}  {files}  "
              f"{row['label']}")

    print(f"\n    {'total':<14} {human(sum(r['bytes'] for r in rows)):>10}")
    if any(r.get("keep") for r in rows):
        print("\n  * worth a second thought before clearing — see --help")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
