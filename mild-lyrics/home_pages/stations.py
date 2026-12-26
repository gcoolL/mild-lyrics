"""Internet radio."""

from __future__ import annotations

import threading

from PyQt6.QtCore import QRectF

from music import radio as RDO
from .common import _quiet, W_


class Stations:
    """Internet radio."""

    def stations_for(self, view: str) -> tuple[list[dict] | None, str]:
        """(rows or None while they are asked for, what went wrong) for a view of the Radio page."""
        if view == "Favourites":
            return self.stations.rows, ""

        q = self.filters.get("station_q", "") if view == "Search" else ""
        wk = f"stations|{view}|{q}"

        if wk not in self.words:
            if self.offline:
                return [], self.off_say("Stations load")

            self.words[wk] = None
            work = ((lambda: RDO.search(q)) if view == "Search" else
                    (lambda: RDO.popular(RDO.country())) if view == "Your country" else (lambda: RDO.popular("")))

            def run():
                try:
                    self.words_ready.emit(wk, {"rows": work()})
                except Exception as e:                      # noqa: BLE001
                    self.words_ready.emit(wk, {"rows": [], "error": str(e)[:120]})

            threading.Thread(target=run, daemon=True, name="stations").start()

        got = self.words.get(wk)

        if got is None:
            return None, ""

        return got.get("rows") or [], "The station list could not be reached." if got.get("error") else ""

    def page_stations(self, p, x, y, w, L) -> float:
        """Radio: the station on air, your kept stations, and the Radio Browser list."""
        S, radio = self.S, self.v.radio
        views = self.STATION_VIEWS + (["Search"] if self.filters.get("station_q") else [])
        view = self.filters.get("stations") or ("Favourites" if self.stations.rows else "Popular")

        if view not in views:
            view = "Popular"

        self.filters["stations"] = view             # the chips light the one shown
        y = self.list_head(p, x, y, w, "stations", "Stations from the community Radio Browser list", views,
                           action="Search stations…", action_kind="station_search")
        st = radio.station if radio is not None and radio.active else None

        if st:
            card = QRectF(x, y, w, S(92))

            self.rr(p, card, S(14), self.a(0.06), self.a(0.10))
            self.cover(p, QRectF(x + S(14), y + S(14), S(64), S(64)), st.get("art", ""), S(8), st.get("name", ""),
                       label=False)

            said = radio.title if radio.playing else "Paused"

            self.text(p, QRectF(x + S(94), y + S(10), w - S(460), S(22)), "ON AIR" if radio.playing else "TUNED TO",
                      11.5, W_.Bold, self.a(0.5), elide=False)
            self.text(p, QRectF(x + S(94), y + S(30), w - S(460), S(28)), st.get("name", ""), 19, W_.Black)
            self.text(p, QRectF(x + S(94), y + S(58), w - S(460), S(22)), said or st.get("sub", ""), 14, W_.Medium,
                      self.a(0.6))

            kept = self.stations.has(st)
            b = self.button(p, x + w - S(16), y + S(26), "Stop", "act", "station_stop", icon="x", right=True)
            b = self.button(p, b.x() - S(8), y + S(26), "Kept" if kept else "Keep", "act", "station_keep",
                            icon="heartF" if kept else "heart", right=True)

            self.button(p, b.x() - S(8), y + S(26), "Pause" if radio.playing else "Play", "act", "station_toggle",
                        icon="pause" if radio.playing else "play", style="primary", right=True)

            y = card.bottom() + S(24)

        rows, why = self.stations_for(view)

        if rows is None:
            return self.empty(p, x, y, w, self.off_say("Stations load") if self.offline else "Asking Radio Browser…")

        if not rows:
            return self.empty(p, x, y, w, why or (
                "No stations kept yet. Play one and press Keep." if view == "Favourites" else
                f"No station is called “{self.filters.get('station_q', '')}”." if view == "Search" else
                "Radio Browser lists none for this country." if view == "Your country" else "No stations were listed."))

        cols = {"L": 8, "M": 6, "S": 4, "XS": 3}[self.bp]

        return self.tiles(p, x, y, w, rows, cols, px=14.5)

    def station_search(self) -> None:
        q, ok = self.v.ask_text("Radio", "Station name:", self.filters.get("station_q", ""))
        q = " ".join(str(q or "").split())

        if ok and q:
            self.filters["station_q"], self.filters["stations"] = q, "Search"

            self.v.update()

    def play_station(self, st: dict) -> None:
        """Tune in (whoever else plays is paused: LyricsView.station_starts); Radio Browser is told."""
        radio = self.v.radio

        if radio is None or self.offline:
            self.say("You're offline" if self.offline else "Radio is not available here")
            return

        if self.v.listen.binds():
            self.say("Stations cannot be shared: end the listen-along first" if self.v.listen.role == "host"
                     else "Leave the listen-along first: a station cannot be shared")
            return

        self.release_pin_for("mild")
        if not radio.play(st):
            self.say("Qt Multimedia is not available, so stations cannot play here")
            return

        threading.Thread(target=lambda: _quiet(RDO.clicked, st.get("uuid", "")), daemon=True,
                         name="station-click").start()
        self.say(f"Tuned to {st.get('name', '')}")
