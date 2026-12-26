"""What only Spotify's own page can answer: lists, search, its audio analysis."""

from __future__ import annotations

import json
import re

import lyric_doc as SL
import lyric_sources as LS
import offload
import stream_source as SS
from words import genius_roman as GR
from .artwork import (
    art_url, JS_ARTISTS, JS_DISCOVER, JS_QUEUE, JS_RECENTS, JS_SEARCH, JS_SUGGEST, JS_TOKEN,
    JS_TRACKS,
)
from .beat import Beat
from .config import load_token
from .players.spotify_page import BEAT_WAIT_MS
from .programs import connect

JS_LEAD_ARTIST = (
    '(() => { try { const d = Spicetify.Player.data,'
    ' it = d && (d.item || d.track);'
    ' return (((it || {}).artists || [])[0] || {}).uri || ""; }'
    ' catch (e) { return ""; } })()')
JS_SKIP_TO = ("(async () => { try {"
              "  await Spicetify.Platform.PlayerAPI.skipTo(%s); return true;"
              "} catch (e) { try { Spicetify.Player.playUri(%s); } catch (e2) {}"
              "  return false; } })()")

RECENTS_SHOWN = 24
INDEX_BATCH = 100
BACKFILL_BATCH = 25
MATCH_LEAST = 0.45                  # how alike a Genius hit and a Spotify track must be
SID_KEPT = 512
SPOTIFY_TOKEN_LEFT = 600            # seconds left under which the kept token is taken anew
KINDS = {"Track": (0, "Songs"), "Album": (1, "Albums"), "Artist": (2, "Artists")}
OTHER_KIND = (3, "On Spotify")


def _with_art(rows) -> list[dict]:
    """The rows that are rows, each with a cover address that can be fetched."""
    rows = [r for r in rows or [] if isinstance(r, dict)]

    for r in rows:
        r["art"] = art_url(r.get("art") or "")

    return rows


def _index_row(entry: dict) -> dict | None:
    """One kept lyric as the index has it, or None where it has no words."""
    doc = SL.payload(entry["body"])
    items = [i for i in (doc.get("Content") or doc.get("Lines") or []) if isinstance(i, dict)]
    lines = [t for t in map(SL.line_text, items) if t and t.strip()]

    if not lines:
        return None

    synced = any(isinstance(i.get("Lead"), dict) and i["Lead"].get("Syllables") for i in items)

    return {"id": entry["id"], "lines": lines, "at": float(doc.get("_spicy_at") or 0),
            "synced": synced, "roman": bool(doc.get("HasTransliterations")),
            "lang": doc.get("Language") or "", "title": "", "artist": ""}


class FetchSpotify:
    """What only Spotify's own page can answer: lists, search, its audio analysis."""

    def _genius_lookup(self, token, tid, title, artist, ours,
                       asides=(), texts=()) -> None:
        """Network + alignment, both off the GUI thread."""
        try:
            got = GR.find_romanisation(token, title, artist, texts=texts)
        except Exception:
            got = None

        if not got:
            self.genius_ready.emit(tid, None, None)
            return

        lines, hit = got

        try:
            # Out of process where there is a pool: up to 1.3s of the GIL.
            mapping = offload.call(GR.align, ours, lines, 0.55, GR.MAX_JOIN,
                                   tuple(asides))
        except Exception:
            mapping = {}

        self.genius_ready.emit(tid, mapping, hit.get("full_title") or "")

    def _song_meta(self) -> dict:
        """The track's details as they were when its walk began.

        Not the slot's: request() overwrites that with the next song's the
        moment the user skips, while this walk may still be uncensoring or
        asking about a duet under ITS track's id.
        """
        meta = getattr(self._here, "meta", None)

        if meta is None:
            with self._lock:
                meta = self._meta

        return dict(meta)

    def _conn(self):
        """The page connection, made under the lock if absent; connect()'s
        SystemExit turned back into a failure."""
        with self._lock:
            cdp = self.cdp

        if cdp is not None:
            return cdp

        try:
            made = connect(self.port)
        except SystemExit as exc:
            raise ConnectionError(str(exc) or "no page to connect to") from exc

        with self._lock:
            if self.cdp is None:
                self.cdp = made

                return made

            cdp = self.cdp

        made.close()
        return cdp

    def _drop(self, cdp=None) -> None:
        """Let go of the page connection after any failed call, since a
        timed-out read leaves the socket mid-frame."""
        with self._lock:
            if cdp is not None and self.cdp is not cdp:
                return

            gone, self.cdp = self.cdp, None

        try:
            if gone:
                gone.close()
        except Exception:                                # noqa: BLE001
            pass

    def _ask(self, js):
        """One evaluation in the page, or None -- and never a bad socket left up.

        None means "no answer", which is all every caller here does with it.
        """
        cdp = None

        try:
            cdp = self._conn()

            return cdp.evaluate(js)
        except Exception:                                # noqa: BLE001
            self._drop(cdp)
            return None

    def _eval(self, js):
        return self._ask(js)

    def page_eval(self, js):
        """One evaluation in the page for a plugin (api.spotify): the value,
        or the failure itself rather than _ask's None. A script that threw
        leaves the socket as good as it was; anything else drops it, as
        _ask does."""
        cdp = self._conn()

        try:
            return cdp.evaluate(js)
        except RuntimeError:
            raise
        except Exception:                                # noqa: BLE001
            self._drop(cdp)
            raise

    def _index_batch(self) -> None:
        """One page of the on-disk lyrics per call, for the index, so lyric
        requests keep being served."""
        batch = LS.spicy_page(self._index_at, INDEX_BATCH)

        if not batch:
            songs, self._index_songs, self._index_at = self._index_songs, [], None

            if not self.stop:
                self.index_ready.emit(songs)

            return

        for entry in batch:
            try:
                row = _index_row(entry)
            except Exception:                                # noqa: BLE001
                continue

            if row:
                self._index_songs.append(row)

        self._index_at += len(batch)

        if not self.stop:
            self.index_progress.emit(len(self._index_songs))

    def _recents_fetch(self):
        got = self._eval(JS_RECENTS % ((RECENTS_SHOWN,) * 3)) or {}

        return _with_art(got.get("tracks")), _with_art(got.get("ctx"))

    def _skip_to(self, uri: str, uid: str) -> None:
        """Jump to an item already in the queue.

        skipTo takes the queue entry, so the uid matters -- the same track can
        legitimately sit in the queue more than once. If the shape is ever
        rejected, playing the uri outright is a worse but working answer.
        """
        self._eval(JS_SKIP_TO % (json.dumps({"uri": uri, "uid": uid}), json.dumps(uri)))

    def _queue_fetch(self):
        got = self._eval(JS_QUEUE)

        if not isinstance(got, dict):
            return None

        now = _with_art([got.get("current")])

        return {"current": now[0] if now else None, "items": _with_art(got.get("items"))}

    def _suggest_fetch(self, artist_uri: str):
        got = self._eval(JS_SUGGEST % json.dumps(artist_uri or ""))

        if not isinstance(got, dict):
            return None

        return {"artist": str(got.get("artist") or ""),
                **{key: [r for r in _with_art(got.get(key)) if r.get("uri")]
                   for key in ("related", "playlists", "top", "mine")}}

    def _discover_fetch(self):
        """Up to eight round trips, so it runs on its own request rather than
        holding up the artist shelves that come back in one."""
        playing = self._eval(JS_LEAD_ARTIST) or ""
        got = self._eval(JS_DISCOVER % json.dumps(playing))

        if not isinstance(got, dict):
            return None

        return {"seed": str(got.get("seed") or ""),
                **{key: [r for r in _with_art(got.get(key)) if r.get("uri")]
                   for key in ("because", "songs")}}

    def _catsearch(self, query: str):
        """Spotify's catalogue. Returns [] rather than raising when the shape
        drifts, so the screen says 'no results' instead of blanking."""
        if len(query) < 2:
            return []

        got = self._eval(JS_SEARCH % json.dumps(query))

        if not isinstance(got, list):
            return []

        rows = [r for r in _with_art(got) if r.get("uri")]

        rows.sort(key=lambda r: KINDS.get(r.get("kind") or "", OTHER_KIND)[0])

        for r in rows:
            r["section"] = KINDS.get(r.get("kind") or "", OTHER_KIND)[1]

        return rows

    def _genius_search(self, query: str):
        """Genius's own lyric search, for the words that are in no cached song.

        The index only knows songs whose lyrics are already on this machine,
        so half-remembered lines from songs never played here found nothing.
        Genius searches the words themselves and needs no token for it.
        """
        try:
            return GR.search_lyrics(query, load_token(), limit=6)
        except Exception:
            return []

    def _genius_match(self, hit: dict):
        """The Spotify track a Genius hit is about, or None below the match
        floor."""
        raw = (hit.get("title") or "").strip()
        title = re.sub(r"[\(\[\{].*?[\)\]\}]", "", raw).strip() or raw
        artist = (hit.get("artist") or "").strip()

        if GR.GENIUS_ACCOUNT.search(artist):
            artist = ""

        if not title:
            return None

        rows = self._catsearch(f"{title} {artist}".strip()) or []
        best, score = None, 0.0

        for r in rows:
            if r.get("kind") != "Track" or not r.get("uri"):
                continue

            s = 0.65 * GR.similar(title, r.get("name") or "")

            s += 0.35 * (GR.similar(artist, r.get("sub") or "") if artist else 0.35)
            if s > score:
                best, score = r, s

        if best is None or score < MATCH_LEAST:
            return None

        return dict(best, score=round(score, 3))

    def _backfill_batch(self) -> None:
        at, ids = self._backfill_at, self._backfill_ids

        if at is None or at >= len(ids):
            self._backfill_at = None

            if not self.stop:
                self.backfill_ready.emit(None)

            return

        if not self.names():                        # offline since it was asked: the rest another time
            self._backfill_at = None

            self.backfill_ready.emit(False)
            return

        chunk = ids[at:at + BACKFILL_BATCH]
        done = at + len(chunk)
        got = [r for r in (self._eval(JS_TRACKS % json.dumps(chunk)) or []) if isinstance(r, dict)]
        named = {r.get("id") for r in got if r.get("name")}

        for tid in chunk:
            # Spotify away, or no name from it: its public embed page, no app needed (2026-10-25)
            if tid in named or self.stop or not self.names() or not (len(tid) == 22 and tid.isalnum()):
                continue

            try:
                e = SS._embed("track", tid)
            except Exception:
                continue

            if e.get("name"):
                got.append({"id": tid, "name": e["name"], "artist": ", ".join(
                    a.get("name", "") for a in e.get("artists") or [] if a.get("name"))})

        if self._backfill_ids is ids:               # else asked anew meanwhile: from its start
            self._backfill_at = done

        if self.stop:
            return

        self.backfill_ready.emit(got)
        self.backfill_progress.emit(done, len(ids))

    def _artists(self, tid: str):
        """Everyone credited on the track, as the page has it."""
        if self.cdp is None:
            return None

        return self._ask(JS_ARTISTS % json.dumps(tid))

    def _audio(self, tid: str, wait_ms: int = BEAT_WAIT_MS):
        """Audio analysis in one round trip (`wait_ms` for the page), dialling
        if there is no socket; asked from `_beat_for`'s thread."""
        return self._ask(Beat.JS % (json.dumps(f"spotify:track:{tid}"), wait_ms))

    def _grab_spotify_token(self) -> None:
        """Keep the desktop app's access token while Spotify is open (only with
        Spotify lookup on), renewed within ten minutes of expiry."""
        if not self.spotify_lookup or LS.spotify_session_left() > SPOTIFY_TOKEN_LEFT:
            return

        got = self._eval(JS_TOKEN)

        if isinstance(got, dict) and got.get("t"):
            LS.keep_spotify_session(str(got["t"]), float(got.get("exp") or 0))

    def _spotify_id(self, tid: str) -> str | None:
        """The Spotify track a non-Spotify player's song is, or None: what Spicy
        Lyrics' search names exact, by the Apple card's names first where sure."""
        try:
            return self._sid_cache[tid]     # one step: the window may empty it meanwhile
        except KeyError:
            pass

        known = LS.spotify_id_known(tid)

        # A kept id is searched once more unless its held doc is a community sync: ids kept
        # before the search (1.2.2) can be another pressing's (Hate CD: the single, Apple only).
        if known and (LS.spotify_id_searched(tid) or LS.community_sync(LS.spicy_held(known))):
            self._sid_cache[tid] = known

            return known

        meta = self._song_meta()

        if not meta.get("title"):
            return known

        try:
            card = LS.apple_card(meta)
        except Exception:                                   # noqa: BLE001
            card = {}

        metas = [dict(meta)]

        if card.get("sure"):
            named = dict(meta)

            named.update({k: card[k] for k in ("title", "artist", "length")
                          if card.get(k)})
            if named != meta:
                metas.insert(0, named)

        found, seen = None, set()

        for m in metas:
            ask = (str(m.get("title") or ""), str(m.get("artist") or ""))

            if ask in seen:
                continue

            seen.add(ask)
            try:
                found = LS.spicy_track_id(ask[0], ask[1], str(m.get("album") or ""),
                                          float(m.get("length") or 0),
                                          clean=m.get("explicit") is False) or None
            except LS.SpicyError as exc:
                self._spicy_failed(exc)
                return known                # not asked: not kept as "none" either

            if found:
                break

        if found or known:
            found = found or known          # unfound now: the kept one stays, checked

            LS.spotify_id_keep(tid, found, searched=True)

        if len(self._sid_cache) > SID_KEPT:
            self._sid_cache.clear()

        self._sid_cache[tid] = found

        return found
