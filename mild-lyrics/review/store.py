"""What the reader has ignored, corrected or flagged, on disk."""

from __future__ import annotations

import json
import pathlib

import lyric_doc as SL
from .report import ERROR, LEVELS, Report, Row, shape, WARN

STORE: pathlib.Path | None = None
_MEMORY: dict = {}


def marks() -> dict:
    """{"ignore": [rule, ...], "flags": [flag, ...], "templates": [...],
    "asked": [...]} -- whatever has been kept, with every list present."""
    got: dict = dict(_MEMORY)

    if STORE is not None:
        try:
            got = json.loads(STORE.read_text(encoding="utf-8"))
        except Exception:                                # noqa: BLE001
            got = {}

    for k in ("ignore", "flags", "templates", "asked"):
        if not isinstance(got.get(k), list):
            got[k] = []

    if not got["templates"]:
        got["templates"] = [dict(t) for t in TEMPLATES]

    return got


def keep_marks(got: dict) -> None:
    global _MEMORY
    if STORE is None:
        _MEMORY = json.loads(json.dumps(got))

        return

    try:
        STORE.parent.mkdir(parents=True, exist_ok=True)

        tmp = STORE.with_suffix(".part")

        tmp.write_text(json.dumps(got, ensure_ascii=False, indent=1),
                       encoding="utf-8")
        tmp.replace(STORE)
    except Exception:                                    # noqa: BLE001
        pass


TEMPLATES = (
    {"says": "Please resync {word}", "level": WARN},
    {"says": "Wrong words here", "level": ERROR},
    {"says": "Timing is off on this line", "level": WARN},
)


def line_key(row: Row) -> str:
    """A line as an ignore or a flag remembers it: its words, folded."""
    return " ".join(SL.unzwsp(row.text()).split()).casefold()


def ignored(held: dict, song: str, f: dict, rows: list) -> bool:
    """Whether a rule the person made hides this finding: one finding, a
    sentence, a kind, or a level."""
    row = rows[f["row"]] if f.get("row") is not None else None

    for r in held.get("ignore") or []:
        if not isinstance(r, dict):
            continue

        if r.get("level") and r.get("level") == f["level"] and not r.get("kind"):
            return True

        if r.get("kind") and r.get("kind") == f["kind"] and not r.get("song") \
                and r.get("says", f["says"]) == f["says"] \
                and r.get("shape", shape(f["says"])) == shape(f["says"]):
            return True

        if (r.get("song") and r.get("song") == song and row is not None
                and r.get("kind") == f["kind"] and r.get("text") == line_key(row)
                and r.get("says", f["says"]) == f["says"]):
            return True

    return False


def ignore(rule: dict) -> None:
    got = marks()

    if rule not in got["ignore"]:
        got["ignore"].append(rule)

    keep_marks(got)


def unignore(rule: dict) -> bool:
    got = marks()

    if rule not in got["ignore"]:
        return False

    got["ignore"].remove(rule)
    keep_marks(got)
    return True


def _flags_on(rep: Report, held: dict, song: str) -> None:
    """The person's own flags, put on the lines they were put on.

    A flag remembers the line by its words, so it stays on the line through
    a re-timing, and one given to every line that reads the same is on all
    of them, the ones added since included.
    """
    for fl in held.get("flags") or []:
        if not isinstance(fl, dict) or fl.get("song") != song:
            continue

        level = fl.get("level") if fl.get("level") in LEVELS else WARN

        for row in rep.rows:
            if row.kind != "lead" or line_key(row) != fl.get("text"):
                continue

            if not fl.get("all") and row.n != fl.get("line"):
                continue

            rep.say(row, level, "custom", str(fl.get("says") or ""))


def add_flag(song: str, row: Row, says: str, level: str, every: bool) -> dict:
    fl = {"song": song, "text": line_key(row), "line": row.n,
          "says": says, "level": level, "all": bool(every)}
    got = marks()

    got["flags"].append(fl)
    keep_marks(got)
    return fl


def drop_flag(fl: dict) -> bool:
    got = marks()

    if fl not in got["flags"]:
        return False

    got["flags"].remove(fl)
    keep_marks(got)
    return True
