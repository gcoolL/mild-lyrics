# `mild-lyrics/popups/upnext_pop.py`

## 2026-12-18 — the up-next card

A small card in the lyrics view's bottom-right corner: the next song's cover,
"UP NEXT", its title and artist. It appears when the playing song has
`upnext_at` seconds left (default 15; 5–120 in fives) and stays
`upnext_for` seconds (default 8; 2–30), fading in and out over 0.35 s.
Settings ▸ Playback ▸ Overlays ▸ Up next: on/off and both times.

- The next song comes from Mild Lyrics' own queue (the next entry, the first
  again with repeat all, none with repeat one or stop-after), else the
  followed player's queue (`queue_items`: Spotify over the port, or a
  plugin's). Spotify's queue counts only while its `current` is the playing
  track; 3 s before the card is due a fresh queue is asked for once a song.
  Other players publish no queue, so no card.
- Once a song; a seek back more than 5 s before the mark lets it show again.
  It goes on a track change, a pause, a seek back, or a click on it. Songs
  shorter than `upnext_at` + 5 s get none.
- Placement follows the toast's: above the transport pill and the now-playing
  bar, inside the part the settings drawer leaves free, and above the toast's
  row while one is up. `y` is whole pixels: GL text at a fraction shivers
  (gl-drawtext-fraction).
- Drawn in the lyrics view only, before the overlays, so menus cover it.

Checked offscreen in the real window (panel and bar layouts) and with a fake
clock for the timing rules; not yet seen on a real screen.

## 2026-12-18 — smaller and see-through

The first card's text was far too big on a 1920×1080 window: `ui_font`'s
size is in points (`QFont(family, size)`), the card was sized in pixels, and
its height was capped at 96 px while the text kept growing (a 20 pt title).
Now everything is pixels from one unit, `u = H / 1080` clamped to 0.8–1.4:
card 56u high and 290u wide, title 14.5u, artist 12u, label 9.5u
(`UpNext._font` sets pixel sizes). The background is 140/255 instead of the
toast's 235, the border 30 instead of 45.

Then too small. Medium is now between the two: card 74u × 360u, title 19.5u,
artist 15.5u, label 12u (about 20 px for the title in a 1080-high window,
against 27 px first and 14.5 px second). A size setting `upnext_size`
(small 0.8, medium 1.0, large 1.25 on `u`) is under Up next, so the size can
be tuned without a code change.
