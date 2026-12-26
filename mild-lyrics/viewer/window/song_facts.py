"""Who sings, who made the lyrics, and where they are from."""

from __future__ import annotations

from PyQt6.QtCore import QRectF

import lyric_doc as SL
import lyric_sources as LS
import renderers as RD
from ..artwork import credited, faces_of, FEAT_RE, split_artists
from ..defaults import BLENDS
from ..event_log import follow_log


FACE_AFTER = 1.0        # s after a song's lyrics came: not while it is still being laid out


class SongFacts:
    """Who sings, who made the lyrics, and where they are from."""

    def on_artists(self, tid: str, got) -> None:
        if not isinstance(got, dict):
            return

        names = got.get("artists")

        if isinstance(names, list) and names:
            self.artists[tid] = [a for a in names
                                 if isinstance(a, dict) and a.get("name")]

        album = got.get("album")

        if isinstance(album, dict) and album.get("uri"):
            self.albums[tid] = album

    def credits(self) -> list:
        """[{name, uri}] for everyone on the track, page first, the player's own list
        second (the local player's, Spotify's MPRIS), its one artist line last."""
        full = self.artists.get(self.clock.tid or "")

        if full:
            return full

        names = [str(a) for a in self.clock.meta.get("artists") or [] if str(a).strip()]
        one = self.clock.meta.get("artist", "")

        return [{"name": a, "uri": ""} for a in names or ([one] if one else [])]

    def artist(self) -> str:
        """Everyone credited, not just whoever MPRIS put first."""
        names = [a["name"] for a in self.credits()]

        return ", ".join(names) or self.clock.meta.get("artist", "")

    def song_title(self) -> str:
        """The title with its parsed guest credit taken out."""
        raw = self.clock.meta.get("title", "")
        _lead, feat = split_artists(raw, self.credits())

        if not feat:
            return raw

        return (FEAT_RE.sub("", raw).strip() or raw)

    def _hot_names(self, people, rect: QRectF, fm, prefix: str = "",
                   centred: bool = False) -> bool:
        """One clickable region per artist on a line of "A, B" names, after
        `prefix`; True if the mouse is over one."""
        names = [str(a.get("name") or "") for a in people]
        text = prefix + ", ".join(names)
        total = fm.horizontalAdvance(text)
        x = rect.x()

        if centred and total < rect.width():
            x += (rect.width() - total) / 2

        x += fm.horizontalAdvance(prefix)

        comma = fm.horizontalAdvance(", ")
        over = False

        for a, name in zip(people, names):
            w = fm.horizontalAdvance(name)
            box = QRectF(x, rect.y(), w, rect.height()).intersected(rect)

            if name and box.width() > 0:              # no uri: its page is found by name
                self.hot.append((box, "artist", a.get("uri") or "name:" + name))

                over = over or box.contains(self.mouse_pos)

            x += w + comma

        return over

    def artist_split(self) -> tuple[str, str]:
        """(who it is by, the guest line) -- the second is "" when there is none."""
        lead, feat = split_artists(self.clock.meta.get("title", ""), self.credits())

        if not feat:
            return ", ".join(a["name"] for a in lead), ""

        how = "feat." if any(a.get("how") == "feat" for a in feat) else "with"

        return (", ".join(a["name"] for a in lead),
                f"{how} " + ", ".join(a["name"] for a in feat))

    def _said_language(self, doc: dict) -> str:
        """The language the panel shows: the corrected answer, not the
        provider's code."""
        claimed = str(doc.get("LanguageISO2") or doc.get("Language") or "")

        try:
            from words import language as LANG

            said = " ".join(str(r.get("text") or "") for r in self.lines[:80])

            if not claimed:
                # Most sources send no code at all; say what the words are.
                return LANG.guess(said) or "—"

            got, _why = LANG.check(claimed, said)
        except Exception:
            return claimed or "—"

        return got or claimed

    def source_name(self, doc: dict) -> str:
        """Where the lyrics on screen came from: the catalogue (not the proxy),
        a blend's makeup, and both sources when words and clock differ."""
        if self.live_shown():
            whose = str(getattr(self, "dropped_from", "") or "")

            return f"the TTML Editor · {whose}" if whose else "the TTML Editor"

        return self.source_name_of(self.source, doc)

    @staticmethod
    def source_name_of(source: str, doc: dict) -> str:
        """source_name for lyrics from `source` (a walk's name: "spicy", "lrclib", a blend), playing
        or not: a song's page said only "Spicy Lyrics", not whose words Spicy had."""
        via = {"apple": "Apple Music", "qq": "QQ Music",
               "deezer": "Deezer", "qaple": "Apple Music with QQ"}
        doc = doc if isinstance(doc, dict) else {}
        src = "" if source == "spicy" else source or ""   # the walk's lead round names it
        alone = str(doc.get("_alone") or "")

        if src in BLENDS and alone:
            src = "" if alone == "spicy" else alone

        name = {"amll": "amll-ttml-db", "apple": "Apple Music",
                "bini": f"Apple Music · {doc.get('_door') or 'BiniLyrics'}",
                "lrcmodel": "lrc.red (model-timed)",
                "file": f"Your file · {doc.get('_file') or 'on this computer'}",
                "unison": "Unison",
                "qq": "QQ Music", "kugou": "Kugou", "kuwo": "Kuwo",
                "netease": "NetEase Cloud Music",
                "deezer": "Deezer", "blend": "Apple Music with QQ",
                "kublend": "Apple Music with Kugou",
                "neblend": "Apple Music with NetEase",
                "triblend": "Apple Music with NetEase and QQ",
                "kutriblend": "Apple Music with NetEase and Kugou",
                "kwblend": "Apple Music with Kuwo",
                "kwtriblend": "Apple Music with NetEase and Kuwo",
                "lrclib": "LRCLIB", "genius": "Genius",
                "youtube": ("YouTube · the video's subtitles"
                            if doc.get("_yt_kind") == "uploaded"
                            else "YouTube · automatic captions")}.get(src)
        made = str(doc.get("_via") or "") if src in BLENDS else ""

        if " + " in made:
            first, *rest = [p.strip() for p in made.split(" + ") if p.strip()]
            first = {"Spotify": "Spicy Lyrics · Spotify",
                     "Spicy Lyrics community": "Spicy Lyrics · community",
                     }.get(first, first)
            name = f"{first} with {' and '.join(rest)}"

        if not name and src:
            return "unknown source"

        if not name:
            was = {"spl": "community", "aml": "Apple Music",
                   "spt": "Spotify"}.get(str(doc.get("source") or ""),
                                         str(doc.get("source") or ""))

            if not was and doc.get("_source_unknown"):
                was = "source unknown"          # the terms: said, not credited to anyone

            name = f"Spicy Lyrics · {was}" if was else "Spicy Lyrics"

        clock = {"netease": "NetEase Cloud Music"}.get(str(doc.get("_timing") or ""))

        if clock:
            return f"{name or 'Spicy Lyrics'} with {clock}"

        if not name:
            return "—"

        up = "" if src in BLENDS else doc.get("_via")
        was = via.get(str(up).lower(), up) if up else ""

        return f"{name} · {was}" if was and was != name else name

    def made_by(self, doc: dict) -> str:
        """Who timed this copy of the song, as one line."""
        return self.made_by_linked(doc)[0]

    def face_room(self, person: dict) -> str:
        """The room after a name for its picture: none where there is none, or it could not be had."""
        face = person.get("avatar")

        return RD.FACE_GAP if self.credit_faces_on and face and face not in self.faces_lost else ""

    def made_by_linked(self, doc: dict, faces: bool = False) -> tuple:
        """The made-by line and its links [(text, url), ...]: the uploader
        credited as maker when Maker is empty; Spicy contributors linked as
        its terms require. `faces`: with room for their pictures."""
        makers, uploaders = credited(doc)

        def names(people) -> str:
            return ", ".join(p["name"] + (self.face_room(p) if faces else "")
                             for p in people)

        bits = []

        if makers:
            bits.append("Made by " + names(makers))

        if uploaders:
            bits.append(("Uploaded by " if makers else "Made by ")
                        + names(uploaders))

        links = [(p["name"], p["url"]) for p in makers + uploaders
                 if p.get("name") and p.get("url")]
        words = str(doc.get("_words_by") or "").strip()

        if words:
            bits.append(words)
            links += [(str(n), str(u)) for n, u in doc.get("_words_links") or ()
                      if n and str(u).startswith("https://genius.com/")]

        return " · ".join(bits), links

    def credit_rows(self, of: tuple | None = None) -> tuple:
        """The credit block under the last line (writers, source, timing), with
        per-row link stretches. `of`: another song's (body, id, name of the file dropped on it)."""
        body, tid, dropped = (self.body, self.clock.tid, "") if of is None else of
        doc = SL.payload(body or {})

        if not doc or of is None and not self.raw:
            return [], []

        out, links = [], []

        def row(text: str, hot=()) -> None:
            out.append(text)
            links.append(list(hot))

        writers = LS.writers_of(doc)

        if writers:
            row(", ".join(writers))

        src = (self.source_name(doc) if of is None else f"the TTML Editor · {dropped}" if dropped
               else self.source_name_of(str(doc.get("_source") or ""), doc))
        unison = [(LS.UNISON_CREDIT,
                   str(doc.get("_unison_song") or "") or LS.UNISON_SITE)]
        uni = str(doc.get("_source") or "") == "unison"

        if uni:
            by = (LS.people_of(LS.maker_slot(doc)) or [None])[0]

            if by and by.get("url"):
                row(LS.UNISON_CREDIT + LS.UNISON_BY + by["name"] + self.face_room(by),
                    unison + [(by["name"], by["url"])])
            else:
                uni = False

                row(LS.UNISON_CREDIT, unison)
        elif src and src != "—":
            row(src)
            if str(doc.get("_via") or "").startswith(LS.BASE_WORDS["unison"]):
                row(LS.UNISON_CREDIT, unison)

        got = getattr(self, "fetcher", None)
        why = got.masks_kept(tid) if got is not None else ""

        if why and not why.startswith(LS.COMMUNITY_SYNC):
            row(f"Masked words kept · {why}")

        made, who = self.made_by_linked(     # the submitter is on Unison's row
            dict(doc, _maker="") if uni else doc, faces=True)

        if of is None:
            self.credit_faces = self.faces_for(doc)

        if made:
            row(made, who)

        return out, links

    def faces_for(self, doc: dict) -> list:
        """[(name, picture)] of those credited, asked for before their names scroll into view."""
        faces = faces_of(doc) if self.credit_faces_on else []

        for _name, url in faces:
            if url not in self.faces:
                self.ask_face(url, FACE_AFTER)

        return faces

    def offset_of(self, tid: str, doc: dict) -> float:
        """track_offset for a song not playing yet, by the sync it will have."""
        origin = " | ".join(x for x in (self.source_name_of(str(doc.get("_source") or ""), doc),
                                        self.made_by(doc)) if x)
        key = f"{tid}@{origin}" if origin else tid

        if key not in self.offsets and tid in self.offsets and not any(
                k.startswith(tid + "@") for k in self.offsets):
            key = tid

        return self.offset + self.offsets.get(key, self.auto_offset(tid, key))

    def log_join(self, event: str, **kw) -> None:
        """A follow.log row for a crossfade's joined lyrics."""
        follow_log("player", event, tid=self.clock.tid, **kw)
