"""Lyrics that come with a song's own file: a .ttml or .lrc of the same name beside it, or
the ones in its tags. Notes: docs/notes/mild-lyrics/local_player.md, 2026-12-21."""

from __future__ import annotations

import pathlib
import re

SIDE = (".ttml", ".lrc")            # in this order when both are there
RANK = {"none": 0, "static": 1, "line": 2, "syllable": 3}
KNOWN: dict[str, tuple] = {}        # song path -> (sync, lyric file name) as last read here
_AMLL = re.compile(r'<amll:meta\b[^>]*\bkey="(\w+)"[^>]*\bvalue="([^"]*)"')
_TTM = re.compile(r"<ttm:(title|name)[^>]*>([^<]+)</ttm:\1>")


def beside(base: str, files: list[str]) -> dict[str, str]:
    """A folder's lyric files, {lower stem: path}; a TTML before an LRC."""
    out: dict[str, str] = {}

    for end in SIDE:
        for f in files:
            if f.lower().endswith(end):
                out.setdefault(f[:-len(end)].lower(), str(pathlib.Path(base) / f))

    return out


def details(path) -> dict:
    """{"title", "artist", "album"} as the lyric file names them; only what it does."""
    import html

    try:
        text = pathlib.Path(path).read_bytes()[:20000].decode("utf-8-sig", "replace")
    except OSError:
        return {}

    if str(path).lower().endswith(".lrc"):
        got = {k: m.group(1).strip() for k, tag in (("title", "ti"), ("artist", "ar"), ("album", "al"))
               if (m := re.search(rf"^\s*\[{tag}:([^\]]*)\]", text, re.M | re.I))}
    else:
        many: dict[str, list] = {}

        for k, v in _AMLL.findall(text):
            many.setdefault(k, []).append(html.unescape(v).strip())

        said = _TTM.search(text)
        got = {"title": (many.get("musicName") or [html.unescape(said.group(2)).strip()
                                                   if said and said.group(1) == "title" else ""])[0],
               "artist": ", ".join(dict.fromkeys(a for a in many.get("artists") or [] if a)),
               "album": (many.get("album") or [""])[0]}

    return {k: v for k, v in got.items() if v}


def _sylt(frame) -> str:
    """An ID3 SYLT frame (text with its milliseconds) as LRC."""
    if getattr(frame, "format", 2) != 2:                # MPEG frames, not milliseconds
        return ""

    rows: list[list] = []
    said = getattr(frame, "text", None) or []
    by_line = any("\n" in str(text) for text, _ms in said)      # else a row a line

    for text, ms in said:
        first, *rest = re.split(r"\r?\n", str(text))

        if first:
            if rows and by_line:
                rows[-1][1] += first
            else:
                rows.append([ms, first])

        for r in rest:
            rows.append([ms, r])

    return "\n".join(f"[{int(ms) // 60000:02d}:{int(ms) % 60000 / 1000:05.2f}]{t.strip()}"
                     for ms, t in rows if t.strip())


def tagged(tags) -> str:
    """The lyrics in a file's tags as text (timed ones first), or ""."""
    if not tags:
        return ""

    texts = []

    if hasattr(tags, "getall"):                         # ID3
        texts += [_sylt(f) for f in tags.getall("SYLT")]
        texts += [str(f.text or "") for f in tags.getall("USLT")]

    for k in ("SYNCEDLYRICS", "LYRICS", "UNSYNCEDLYRICS", "\xa9lyr", "WM/Lyrics"):
        try:
            v = tags.get(k)
        except Exception:                                # noqa: BLE001
            v = None

        for x in v if isinstance(v, (list, tuple)) else [v] if v is not None else []:
            texts.append(str(getattr(x, "value", x) or ""))

    texts = [t for t in texts if t.strip()]

    return next((t for t in texts if re.search(r"\[\d+:\d\d|<tt[\s>]", t)), texts[0] if texts else "")


def in_tags(path) -> str:
    try:
        import mutagen

        f = mutagen.File(str(path))
    except Exception:                                    # noqa: BLE001
        return ""

    return tagged(getattr(f, "tags", None))


def read(path) -> dict | None:
    """The best lyrics that come with the song at `path`, as a document, or None. The file
    beside it wins a tie with its tags. What was found is kept in KNOWN."""
    import lyric_sources as LS
    from words import lyric_formats as LF

    p = pathlib.Path(path)
    best, rank = None, 0

    try:
        side = beside(str(p.parent), [q.name for q in p.parent.iterdir() if q.suffix.lower() in SIDE])
    except OSError:
        side = {}

    def tags():
        text = in_tags(p)

        return LF.read_bytes(text.encode("utf-8", "replace")) if text else None

    mine = side.get(p.stem.lower())

    for name, get in ((pathlib.Path(mine).name, lambda: LF.read(mine)) if mine else (None, None),
                      ("the song's tags", tags)):
        if get is None or rank >= RANK["syllable"]:
            continue

        try:
            doc = get()
            got = RANK.get(LS.quality(doc), 0) if doc else 0
        except Exception:                                # noqa: BLE001
            continue

        if got > rank:
            best, rank = {**doc, "_source": "file", "_file": name}, got

    if len(KNOWN) > 512:
        KNOWN.clear()

    KNOWN[str(path)] = (LS.quality(best), best["_file"]) if best else ("", "")

    return best
