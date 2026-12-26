# `mild-lyrics/words/line_loop.py`

## 2026-11-16 — line loop and A-B repeat

After Poweramp's A-B repeat and LyricsTraining's practice mode. J loops the
line being sung; Shift+J marks a start, then an end, and loops between them.
The same key again, a click on the pill, another song, or a seek further than
`AWAY` (2 s) outside the span ends it. Never saved.

`Loop` belongs to the window and ticks every 40 ms while a span is set. At
the span's end it calls the window's `seek_song`, so the own player, Spotify
and the editor's audio are all reached the way a key seek reaches them, and
`follow.log` names `line_loop` as the caller.

  * A line's span is the lead line under the position
    (`desktop_strip.state`: ad-libs and credits are not lines to loop), from
    `LEAD` (0.3 s) before its start to `TAIL` (0.15 s) past its last sung
    moment, and never into the next line's first syllable.
  * Spans are kept in the lyric's own time; the track offset is added when
    seeking and when the pill writes its times.
  * After a seek the player has `SETTLE` (0.7 s) to act before it is asked
    again: Spotify answers a seek late, and asking every tick queued them.
  * A listen-along listener cannot loop: their place is the sharer's.

The pill sits after Search and Sing over the lyrics, only while a loop or a
waiting start mark exists.

Tests: `tests/test_line_loop.py` (30). Not tried against a real player:
whether Spotify's seek lands early enough that the first syllable is heard
with a 0.3 s lead.
