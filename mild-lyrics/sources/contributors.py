"""Who wrote a song, who timed its lyric and put it up, and whose a person refuses or prefers.
Notes: docs/notes/mild-lyrics/lyric_sources.md."""

from __future__ import annotations

import re
import threading
import unicodedata

import lyric_doc as SL

UNNAMED = "an unnamed contributor"
# What stands in a songwriter credit for nobody: "UNKNOWN WRITER", "NM UNKNOWN WRITER", "-". The whole name only:
# Unknown Brain is an act, and "[traditional]" says something.
NO_WRITER = re.compile(r"(?:nm\s+)?unknown\s+(?:song)?writers?|[-–—]+", re.I)


def no_writer(name) -> bool:
    """Whether a songwriter's name is empty or one of the placeholders for nobody."""
    name = str(name or "").strip()

    return not name or NO_WRITER.fullmatch(name) is not None


def writers_of(doc) -> list[str]:
    """The songwriters a lyric names, without the placeholders."""
    return [str(w).strip() for w in (doc or {}).get("SongWriters") or [] if not no_writer(w)]


def shown_name(name) -> str:
    """A display name without control, format, unassigned or orphan combining
    characters; "" where nothing was left."""
    out = []

    for ch in unicodedata.normalize("NFC", str(name or "")):
        cat = unicodedata.category(ch)

        if cat in ("Cc", "Cf", "Cn", "Co", "Cs"):
            continue

        if cat.startswith("M") and not (out and not out[-1].isspace()):
            continue

        out.append(ch)

    got = re.sub(r"\s+", " ", "".join(out)).strip()

    return got if any(unicodedata.category(c)[0] in "LNSP" for c in got) else ""


def people_of(v) -> list[dict]:
    """A credit slot as people: [{name, id, url}] from an object, list or bare
    name; the id is what follows a rename."""
    if isinstance(v, (dict, str)):
        v = [v]

    out: list[dict] = []

    for one in v if isinstance(v, list) else []:
        if isinstance(one, dict):
            name = shown_name(one.get("username") or one.get("name") or "")
            uid = str(one.get("id") or "").strip()
            url = str(one.get("url") or "").strip()
            face = str(one.get("avatar") or one.get("avatarUrl") or "").strip()
        else:
            name, uid, url, face = str(one or "").strip(), "", "", ""

        if not name and not uid:
            continue

        if not name:
            name = UNNAMED

        got = {"name": name, "id": uid, "url": url}

        if face:
            got["avatar"] = face

        if not any(same_person(got, had) for had in out):
            out.append(got)

    return out


def people(v) -> list[str]:
    """The same slot as bare names, for everything that only prints them."""
    return [p["name"] for p in people_of(v) if p["name"]]


def maker_slot(doc: dict):
    """`_maker` with `_maker_id`, `_maker_url` and `_maker_avatar` put back
    together as one person."""
    name = doc.get("_maker") if isinstance(doc, dict) else None

    if not isinstance(name, str) or not name.strip():
        return name

    uid = str(doc.get("_maker_id") or "").strip()
    face = str(doc.get("_maker_avatar") or "").strip()
    url = str(doc.get("_maker_url") or "").strip()

    if not uid and not face and not url:
        return name

    return {"name": name, "id": uid, "avatar": face, "url": url}


def credits_of(body) -> list[dict]:
    """Everybody a document credits with its timing, best claim first, across
    Spicy, amll, Unison and SyncedBy. Not songwriters."""
    doc = SL.payload(body or {})
    meta = doc.get("TTMLUploadMetadata")
    meta = meta if isinstance(meta, dict) else {}
    out: list[dict] = []

    for slot in (meta.get("Maker"), meta.get("Uploader"),
                 maker_slot(doc), doc.get("SyncedBy")):
        for one in people_of(slot):
            if not any(same_person(one, had) for had in out):
                out.append(one)

    return out


def makers_of(body) -> list[dict]:
    """Whoever made the timing, the uploader only where nobody else is named."""
    doc = SL.payload(body or {})
    meta = doc.get("TTMLUploadMetadata")
    meta = meta if isinstance(meta, dict) else {}
    out: list[dict] = []

    for slot in (meta.get("Maker"), maker_slot(doc), doc.get("SyncedBy")):
        for one in people_of(slot):
            if not any(same_person(one, had) for had in out):
                out.append(one)

    return out or people_of(meta.get("Uploader"))


def credited(body) -> list[str]:
    """The same credits as bare names, best claim first."""
    return [c["name"] for c in credits_of(body) if c["name"]]


def whose(name: str) -> str:
    """One credited name as compared: case and spacing folded, a leading @
    dropped."""
    return re.sub(r"\s+", " ", str(name or "").strip().lstrip("@")).casefold()


def match_key(who) -> str:
    """The one handle an entry is matched by: its id, or its name until then."""
    uid = _uid(who)

    if uid:
        return "#" + uid

    return whose(who.get("name") if isinstance(who, dict) else who)


def _uid(who) -> str:
    """One person's stable id, casefolded, or "" where there is none."""
    if not isinstance(who, dict):
        return ""

    return str(who.get("id") or "").strip().casefold()


def same_person(a, b) -> bool:
    """Whether two credits are one person: the ids decide where both have one,
    else the names."""
    one, two = _uid(a), _uid(b)

    if one and two:
        return one == two

    left, right = whose(a.get("name") if isinstance(a, dict) else a), \
        whose(b.get("name") if isinstance(b, dict) else b)

    return bool(left) and left == right


def answers_to(entry, credit) -> bool:
    """Whether a credit is somebody a roster entry means: an entry with an id
    means that account only; one without matches by name (see Roster.met)."""
    uid = _uid(entry)

    if uid:
        return uid == _uid(credit)

    left = whose(entry.get("name") if isinstance(entry, dict) else entry)
    right = whose(credit.get("name") if isinstance(credit, dict) else credit)

    return bool(left) and left == right


def person_list(raw) -> list[dict]:
    """One person list from any stored, typed or passed shape (comma-separated
    names); id-only entries kept."""
    if isinstance(raw, (dict, str)) or raw is None:
        raw = str(raw or "").split(",") if not isinstance(raw, dict) else [raw]

    out: list[dict] = []

    for one in raw if isinstance(raw, (list, tuple)) else []:
        if isinstance(one, dict):
            name = str(one.get("name") or one.get("username") or "").strip()
            uid = str(one.get("id") or "").strip()
        else:
            name, uid = str(one or "").strip(), ""

        name = re.sub(r"\s+", " ", name)

        if not name and not uid:
            continue

        got = {"name": name, "id": uid}

        if not any(same_person(got, had) for had in out):
            out.append(got)

    return out


def name_list(raw) -> list[str]:
    """The same list as the names in it, as typed, with the empties dropped."""
    return [p["name"] for p in person_list(raw) if p["name"]]


def with_ids(want, had) -> list[dict]:
    """`want` as typed, given the ids the old list knew for the same names."""
    knew = {whose(p["name"]): p["id"] for p in person_list(had)
            if p["id"] and whose(p["name"])}
    out = []

    for one in person_list(want):
        uid = one["id"] or knew.get(whose(one["name"]), "")

        out.append({"name": one["name"], "id": uid})

    return out


class Roster:
    """Whose syncs to refuse (SKIP, by maker) and whose win a tie (PICK),
    matched by id or name; matches noted in `met`."""

    __slots__ = ("skip", "pick", "skip_people", "pick_people", "_met", "_lock")

    def __init__(self, skip=(), pick=()) -> None:
        self.skip_people = person_list(skip)
        self.pick_people = [p for p in person_list(pick)
                            if not any(same_person(p, q) for q in self.skip_people)]
        self.skip = frozenset(match_key(p) for p in self.skip_people)
        self.pick = frozenset(match_key(p) for p in self.pick_people)
        self._met: dict = {}
        self._lock = threading.Lock()

    def __bool__(self) -> bool:
        return bool(self.skip_people or self.pick_people)

    def _hit(self, key: str, people: list, credits: list) -> bool:
        """Whether any credit answers to any entry, noting each that does."""
        hit = False

        for p in people:
            for c in credits:
                if not answers_to(p, c):
                    continue

                hit = True

                if _uid(c) and c.get("name") != UNNAMED:
                    with self._lock:
                        self._met.setdefault((key, match_key(p)), {}) \
                            .setdefault(_uid(c), {"name": c.get("name") or "",
                                                  "id": str(c["id"]).strip()})

        return hit

    def blocks(self, body) -> bool:
        """Whether this document is somebody's the user has refused."""
        return bool(self.skip_people) and self._hit(
            "people_skip", self.skip_people, makers_of(body))

    def likes(self, body) -> bool:
        """Whether this document is somebody's the user asked for by name."""
        if not self.pick_people or self.blocks(body):
            return False

        return self._hit("people_pick", self.pick_people, credits_of(body))

    def fork(self) -> "Roster":
        """The same lists with a `met` of their own, for one track's walk --
        so what a walk ahead met is not mistaken for the song playing."""
        out = Roster.__new__(Roster)

        for k in ("skip", "pick", "skip_people", "pick_people"):
            setattr(out, k, getattr(self, k))

        out._met, out._lock = {}, threading.Lock()

        return out

    def met(self) -> dict:
        """Who each entry was matched to so far, with an id: {(list, entry
        key): {id: {name, id}}}. More than one id under a waiting entry means
        two accounts share the name, which the caller has to settle."""
        with self._lock:
            return {k: dict(v) for k, v in self._met.items()}

    def key(self) -> str:
        """The lists as one string of match keys for the cache key; empty for
        an empty roster. "m" marks maker-only skips."""
        if not self:
            return ""

        return ("m-" + ",".join(sorted(self.skip))
                + "+" + ",".join(sorted(self.pick)))
