"""Everything that crosses the wire, checked on the way in."""

from __future__ import annotations

import math
import re
import time
from dataclasses import replace

from .. import model as M
from .limits import (
    AGENT, Bad, CAN, CONTROL, MAX_BG, MAX_CHAT, MAX_CHAT_KEPT, MAX_LINES, MAX_META_KEYS,
    MAX_META_LIST, MAX_META_STR, MAX_NAME, MAX_NOTE, MAX_NOTES_LINE, MAX_OPS, MAX_PART_LINES,
    MAX_PART_WORDS, MAX_PARTS, MAX_ROMAN, MAX_SYLS, MAX_TEXT, MAX_TIME, META_KEY, SAID_CONTROL,
    UID,
)


def _finite(x) -> float | None:
    """A number as a float; None for anything else. JSON has whole numbers no
    float can hold, and float() raises on those."""
    if isinstance(x, bool) or not isinstance(x, (int, float)):
        return None

    try:
        x = float(x)
    except OverflowError:
        return None

    return x if math.isfinite(x) else None


def _num(x, what: str) -> float | None:
    if x is None:
        return None

    got = _finite(x)

    if got is None or not 0.0 <= got <= MAX_TIME:
        raise Bad(f"{what}: not a time")

    return got


def _str(x, cap: int, what: str) -> str:
    if not isinstance(x, str):
        raise Bad(f"{what}: not text")

    if len(x) > cap:
        raise Bad(f"{what}: too long")

    return x


def _list(x, cap: int, what: str) -> list:
    if not isinstance(x, list):
        raise Bad(f"{what}: not a list")

    if len(x) > cap:
        raise Bad(f"{what}: too many")

    return x


def _uid(x) -> str:
    if not isinstance(x, str) or not UID.match(x):
        raise Bad("uid")

    return x


def _pid(key) -> int:
    """A person's number as it is written in a JSON key."""
    if not isinstance(key, str) or not PID.match(key):
        raise Bad("person")

    return int(key)


def colour_in(x) -> str:
    return x if isinstance(x, str) and COLOUR.match(x) else "#a0a8ff"


def _plain(x, cap: int = 120) -> str:
    """Text from somebody else, as it may be shown: plain, one line, short."""
    return CONTROL.sub("", x).strip()[:cap] if isinstance(x, str) else ""


def group_out(g: M.Group) -> dict:
    return {"r": g.roman, "i": g.lead_in,
            "y": [[s.text, s.start, s.end, s.part, s.roman] for s in g.syls]}


def group_in(obj) -> M.Group:
    if not isinstance(obj, dict):
        raise Bad("group")

    syls = []

    for row in _list(obj.get("y"), MAX_SYLS, "syllables"):
        if not isinstance(row, list) or len(row) != 5:
            raise Bad("syllable")

        text, start, end, part, roman = row

        if not isinstance(part, bool):
            raise Bad("syllable join")

        syls.append(M.Syl(_str(text, MAX_TEXT, "text"), _num(start, "start"),
                          _num(end, "end"), part,
                          _str(roman, MAX_ROMAN, "reading")))

    lead_in = obj.get("i")

    if not isinstance(lead_in, bool):
        raise Bad("lead_in")

    return M.Group(syls, lead_in, _str(obj.get("r"), MAX_ROMAN, "reading"))


def line_out(ln: M.Line) -> dict:
    out = {"a": ln.agent, "s": ln.start, "e": ln.end,
           "l": group_out(ln.lead), "b": [group_out(g) for g in ln.bg]}

    if ln.song_part is not None:
        out["p"] = list(ln.song_part)       # an older editor passes it over

    return out


def song_part_in(raw) -> tuple | None:
    """The part of the song a line is in: [key, name]."""
    if raw is None:
        return None

    if len(_list(raw, 2, "song part")) != 2:
        raise Bad("song part")

    return (_str(raw[0], MAX_NAME, "song part"),
            M.PN.clean(_str(raw[1], M.PN.MOST, "song part")))


def merge_part(base: M.Line, theirs: M.Line, now: M.Line) -> None:
    """`theirs` with the part of the song it is in as it is by now, unless
    this edit is what changed it. Never a reason to refuse an edit: naming a
    chorus and timing a line of it do not touch the same thing."""
    if theirs.song_part == base.song_part:
        theirs.song_part = now.song_part

    base.song_part = now.song_part


def only_part(old: M.Line, new: M.Line) -> bool:
    """Whether the part of the song is all that differs."""
    return old.song_part != new.song_part and \
        old == replace(new, song_part=old.song_part)


def line_in(obj, uid: str) -> M.Line:
    if not isinstance(obj, dict):
        raise Bad("line")

    agent = obj.get("a")

    if not isinstance(agent, str) or not AGENT.match(agent):
        raise Bad("agent")

    bg = [group_in(g) for g in _list(obj.get("b"), MAX_BG, "backing")]

    return M.Line(group_in(obj.get("l")), bg, agent, _num(obj.get("s"), "start"),
                  _num(obj.get("e"), "end"), _uid(uid),
                  song_part_in(obj.get("p")))


def meta_in(obj) -> dict:
    if not isinstance(obj, dict) or len(obj) > MAX_META_KEYS:
        raise Bad("meta")

    out = {}

    for k, v in obj.items():
        if not isinstance(k, str) or not META_KEY.match(k):
            raise Bad("meta key")

        if v is None or isinstance(v, bool):
            out[k] = v
        elif isinstance(v, (int, float)):
            if _finite(v) is None:
                raise Bad("meta number")

            out[k] = v
        elif isinstance(v, str):
            out[k] = _str(v, MAX_META_STR, "meta")
        elif isinstance(v, list):
            out[k] = [_str(x, MAX_META_STR, "meta")
                      for x in _list(v, MAX_META_LIST, "meta")]
        else:
            raise Bad("meta value")

    return out


def meta_out(meta: dict) -> dict:
    """The header as it can travel. A value the protocol would refuse from a
    peer is not sent either -- it stays in this editor's own copy."""
    out = {}

    for k, v in meta.items():
        try:
            out.update(meta_in({k: list(v) if isinstance(v, tuple) else v}))
        except Bad:
            continue

    return out


def parts_in(obj) -> list:
    out = []

    for part in _list(obj, MAX_PARTS, "parts"):
        lines = []

        for words in _list(part, MAX_PART_LINES, "part"):
            lines.append(tuple(_str(w, MAX_TEXT, "part word")
                               for w in _list(words, MAX_PART_WORDS, "part line")))

        out.append(tuple(lines))

    return out


def parts_out(parts: list) -> list:
    return [[list(words) for words in part] for part in parts]


def doc_out(doc: M.Doc) -> dict:
    return {"lines": [[ln.uid, line_out(ln)] for ln in doc.lines],
            "meta": meta_out(doc.meta), "parts": parts_out(doc.parts)}


def doc_in(obj) -> M.Doc:
    if not isinstance(obj, dict):
        raise Bad("document")

    lines, seen = [], set()

    for row in _list(obj.get("lines"), MAX_LINES, "lines"):
        if not isinstance(row, list) or len(row) != 2:
            raise Bad("line row")

        ln = line_in(row[1], row[0])

        if ln.uid in seen:
            raise Bad("uid twice")

        seen.add(ln.uid)
        lines.append(ln)

    return M.Doc(lines, meta_in(obj.get("meta")), parts_in(obj.get("parts")))


def ops_in(raw) -> list[dict]:
    """A peer's list of operations, checked and rebuilt -- never passed on as
    it came, so a field the protocol does not have cannot ride along."""
    out = []

    for op in _list(raw, MAX_OPS, "ops"):
        if not isinstance(op, dict):
            raise Bad("op")

        kind = op.get("o")

        if kind == "set":
            uid = _uid(op.get("u"))

            got = {"o": "set", "u": uid,
                   "l": line_out(line_in(op.get("l"), uid))}

            if op.get("b") is not None:
                line_in(op["b"], uid)

                got["b"] = op["b"]

            if op.get("m") is True:
                got["m"] = True

            out.append(got)
        elif kind == "del":
            out.append({"o": "del", "u": _uid(op.get("u"))})
        elif kind == "order":
            uids = [_uid(u) for u in _list(op.get("u"), MAX_LINES, "order")]

            if len(set(uids)) != len(uids):
                raise Bad("order: uid twice")

            out.append({"o": "order", "u": uids})
        elif kind == "meta":
            out.append({"o": "meta", "m": meta_in(op.get("m"))})
        elif kind == "parts":
            out.append({"o": "parts", "p": parts_out(parts_in(op.get("p")))})
        else:
            raise Bad("op kind")

    return out


COLOUR = re.compile(r"#[0-9a-fA-F]{6}\Z")
PID = re.compile(r"[0-9]{1,9}\Z")
YT_ID = re.compile(r"[A-Za-z0-9_-]{11}\Z")
SC_PART = re.compile(r"[A-Za-z0-9_-]{1,100}\Z")
SPOTIFY_ID = re.compile(r"[A-Za-z0-9]{22}\Z")


def song_url(url) -> str:
    """A YouTube or SoundCloud link rebuilt from the bare id the host sent, or
    ''. Never the host's own string."""
    if not isinstance(url, str) or len(url) > 300:
        return ""

    try:
        from urllib.parse import parse_qs, urlsplit

        u = urlsplit(url.strip())
    except ValueError:
        return ""

    host = (u.hostname or "").lower()

    if u.scheme not in ("https", "http"):
        return ""

    if host in ("youtube.com", "www.youtube.com", "m.youtube.com",
                "music.youtube.com") and u.path == "/watch":
        vid = (parse_qs(u.query).get("v") or [""])[0]

        return f"https://www.youtube.com/watch?v={vid}" if YT_ID.match(vid) else ""

    if host == "youtu.be":
        vid = u.path.strip("/")

        return f"https://www.youtube.com/watch?v={vid}" if YT_ID.match(vid) else ""

    if host in ("soundcloud.com", "www.soundcloud.com", "m.soundcloud.com"):
        parts = [x for x in u.path.split("/") if x]

        if len(parts) == 2 and all(SC_PART.match(x) for x in parts) \
                and parts[0] not in ("search", "discover", "you", "stream"):
            return f"https://soundcloud.com/{parts[0]}/{parts[1]}"

    return ""


def song_in(msg) -> dict:
    """What the host is timing against, checked: which upload (if it came
    from one), the names to search by otherwise, and how long it is."""
    if not isinstance(msg, dict):
        raise Bad("song")

    dur = _num(msg.get("dur") or 0.0, "song length") or 0.0
    tid = msg.get("tid") if isinstance(msg.get("tid"), str) and \
        SPOTIFY_ID.match(msg.get("tid")) else ""

    return {"url": song_url(msg.get("url")),
            "title": _plain(msg.get("title"), MAX_META_STR),
            "artist": _plain(msg.get("artist"), MAX_META_STR),
            "dur": dur, "tid": tid}


def said_text(x, cap: int, what: str = "note") -> str:
    """Something a person wrote, as it may be kept and shown: plain, one
    paragraph, at most `cap` characters."""
    if not isinstance(x, str):
        raise Bad(what)

    x = " ".join(SAID_CONTROL.sub(" ", x.replace("<", "‹").replace(">", "›"))
                 .split())

    if not x:
        raise Bad(f"empty {what}")

    return x[:cap]


def note_text(x) -> str:
    """A note as it may be kept and shown: plain, one paragraph, short."""
    return said_text(x, MAX_NOTE, "note")


def chat_text(x) -> str:
    return said_text(x, MAX_CHAT, "chat message")


def chat_in(raw) -> list[dict]:
    """Chat messages from the host, checked: {i, n (name), c (colour), x}."""
    out = []

    for m in _list(raw, MAX_CHAT_KEPT, "chat"):
        if not isinstance(m, dict):
            raise Bad("chat")

        i, by = m.get("i"), m.get("by")

        if not isinstance(i, int) or isinstance(i, bool):
            raise Bad("chat id")

        out.append({"i": i, "by": by if isinstance(by, int)
                    and not isinstance(by, bool) else -1,
                    "n": clean_name(m.get("n")), "c": colour_in(m.get("c")),
                    "x": chat_text(m.get("x"))})

    return out


def play_in(msg) -> dict:
    """Where somebody's song is: {p: seconds, go: playing, r: speed}."""
    if not isinstance(msg, dict):
        raise Bad("playhead")

    p = _num(msg.get("p"), "playhead")
    speed = _finite(msg.get("r"))

    return {"p": p or 0.0, "go": msg.get("go") is True,
            "r": speed if speed is not None and 0.1 <= speed <= 4.0 else 1.0}


def playing_now(st: dict | None, now: float | None = None):
    """(seconds, playing, speed) of a playhead heard at st["at"], carried
    forward to now -- or None."""
    if not st:
        return None

    now = time.monotonic() if now is None else now
    p = st["p"] + (max(0.0, now - st["at"]) * st["r"] if st["go"] else 0.0)

    return min(p, MAX_TIME), st["go"], st["r"]


def can_in(raw) -> set:
    """Which of CAN an editor says it knows; anything else is ignored."""
    return {x for x in raw if x in CAN} if isinstance(raw, list) \
        and len(raw) <= 32 else set()       # `in` a tuple: nothing is hashed


def notes_in(raw) -> list[dict]:
    out = []

    for n in _list(raw, MAX_NOTES_LINE, "notes"):
        if not isinstance(n, dict):
            raise Bad("note")

        i, by = n.get("i"), n.get("by")

        if not isinstance(i, int) or isinstance(i, bool) or \
                not isinstance(by, int) or isinstance(by, bool):
            raise Bad("note id")

        out.append({"i": i, "by": by, "n": clean_name(n.get("n")),
                    "x": note_text(n.get("x"))})

    return out


def clean_name(x) -> str:
    """A name as it may be shown: plain text, one line, short."""
    if not isinstance(x, str):
        return "someone"

    x = CONTROL.sub("", x).strip()[:MAX_NAME].strip()

    return x or "someone"

