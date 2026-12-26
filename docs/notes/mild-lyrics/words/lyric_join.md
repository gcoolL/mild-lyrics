# `mild-lyrics/words/lyric_join.py`

## 2026-12-24 — A crossfade's two songs in one lyric column

Settings ▸ Player ▸ Crossfade lyrics (`home_fade_lyrics`: always / on overlaps / never; "on overlaps" is the
default, an old saved `True` becomes it and `False` becomes "never"). While Mild Lyrics' own player crossfades,
the column carries on: this song's lines and credits, then the next one's, each lit by its own audio
(in time order where both are sung: 2026-12-25 below).
Nothing is cleared at the song change, and the first song's lines go once they are out of sight.

**What the rest of the window sees.** `v.lines`, `line_rects`, `activation`, `focus_idx` and `position()`
are always the playing song's alone. The joined list stands in for them only inside `Joins.column()`,
on the GUI thread, around `tick_column` and `render.paint`. So the remote, the strip, Discord, plugins,
line loop and clicks need to know nothing of it. Renderers read `v.join` (None outside).

**One clock.** The whole column runs on song a's clock until a is gone; b's lines are copies moved `by`
seconds. `by = raw_by - off_a + off_b`: what the player says (`LocalPlayer.crossing` before the fade,
`crossed` from its first sound), less both songs' lyric offsets. It is followed when it is more than
`NEAR_S` (12 ms) from what is drawn. At the hand-over the player's reading turns to b's, and
`Joins.at` puts it back on a's clock (`base`). The window's clock learns of the change up to a poll late, so
the column runs on by itself until then, and is eased onto b's first readings over `SETTLE_S`.

**Life.** `look` (each poll) builds b's lines from the fetch-ahead pick (`Fetcher.coming_pick`, which does
not take it: the load still does, gets the same lines, and changes nothing) 30 s before the fade, laid out
0.8 ms a frame first. `turn` / `take_over` at the song change; `_keep_up` when either song's lines are made
again; `_gone` / `end` when a's last line is past the top. `end` moves the scroll, springs and running
glides by the height that went, so every line stands where it stood.

**When it does not join**, and the new song starts afresh as before: either song untimed, the next song's
lyrics not known yet, no words at once (above), review or a game up, a skip, no crossfade (listen along, repeat
one, casting), or a plugin's renderer, whose pages are one song's.

**Overlaps.** "on overlaps" joins only when both songs' words are heard at once for `OVERLAP_S` (0.1 s) or
more: `Join.shared`, from a's last word (`words_end`) to b's first on one clock. Otherwise the song change is
the ordinary one. A line-timed line counts at most `LINE_MOST` (6 s), since the last one's end is often the
song's. The planned `by` can change (smart fades), so a column whose words no longer meet comes off before the
fade, and may come back; once both songs sound it stays.

**Whose song it is.** Two ids of one song keep the column (`turn(same)`), but the queue's next row is another
playback whatever it is called. "[dearth]" had no name with its brackets off, so X, "[dearth]", X counted as X
twice: the hand-over was skipped, b's lines stood in the column twice, and every jump went to the wrong copy.
`_plain_name` keeps an all-bracket name now, and `_seen_song` is set at every change.

**Files dropped on a song** join both ways: `_begin` takes `LS.dropped_for(tid)` before the fetched pick, with
the window's offset only and the name in the credits as after the change. `take_over` puts it up at once;
`restore_dropped` finds it there a moment later. Untimed or longer than `LONG_DOC` lines: no column.

**Going to the other song.** A click on its line (`other_at`, `go`), Down past the playing song's last line and
Up before its first (`step_line`). `going` holds the column at that line until that song's clock is within
`LANDED_S` of it, 15 s at most, so it glides there as within one song. Down on a last line with nothing below
does nothing; it used to go back up to that line's start.

**The sound** goes over in a moment, either way: `LocalPlayer.song_at`, in local_player.md. A quarter of a second
with both heard and no gap; it was a cut with 0.1 s of silence. The crossfade itself comes again after a click back.
The picture takes the **Background fade**:
- **The wall.** A change of song during a wall's fade starts from the mix on screen (`Scene._scene_shown`). It took
  the newer wall alone, so a click back halfway made it jump in one frame: 9 of 255 on mesh, 38 to 43 on art,
  46 to 52 on kawarp. The largest step a frame is 0.3, 1.2 and 1.9 now, with paints as quick as before. Only
  for what is the song's own (`SONG_IN_KEY`: colours, cover, section): a slider being dragged still shows its last
  value at once.
- **The cover**, on such a click only (`cover_over`, `cover_mix`). The old one stands until the new one is
  loaded, 3 s at most. Every other song change swaps it at once, as before.

With Background fade at 0 the picture changes at once. The title and artist change at the click.

**Colours.** `sung_colour` and the duet tint follow the cover, so a line is marked with its song (`_song`) and
takes that song's palette (`Joins.palette`): a's kept at the hand-over, b's read ahead on a thread. Until b's
own cover is really the one in use (`look_own`), its lines keep the colours read ahead. An animated cover's
colours are not known ahead: b starts in its still's and changes when the animation is ready.

**Credits.** a's block (or b's, with credits on top) sits between the two in renderers with a column. The
pinned ones show it from a's last word until b's first, and for at least `CREDITS_S` (4 s) when b sings at
once: under the sung line there is room for both. In a column their light is that of the resting lines beside
them (`credits_light`, `resting`); their own only in a gap between the songs or after the last word (`quiet`).
At full light they drew the eye while both songs were being sung (121–137 beside lines at 48–60). Pin credits holds the block that is due, one at a time.

**Unloading waits** for the wheel (and `BACK_S` after it, while the column glides back), for those 4 s, and for Spotlight's outgoing line. b's intro dots start
after a's last line, or "next start" scrolling would leave a line still being sung.

Sought back to b's start, a is taken away at once: its last lines would light with nothing singing them.

**Measured.**
- Two noise files crossfaded by the real player into a private null output, recorded and located by
  correlation. Two players: said 9.0460, heard 9.0453 (0.7 ms). One engine (`gapless_player`): exact.
- The real window, fetcher, clock and player on that output (flow, amll, Spicy, Braccato, Karaoke, both
  engines): joined, carried on, let go of.
- Offscreen on a fake clock, unloading against never unloading: every line at the same place in all nine
  renderers, and the frames compared pixel for pixel are identical (flow, amll, cards, Spicy, Braccato).
- Not heard on speakers.

Two faults only the real run showed: the poll saw "nothing next" between the player's change and the
clock's (taken for a cancelled crossfade), and `local_ahead` took no count.

The player names no crossfade for a moment while a song loads after going back; `look` waits `LOST_S` (0.7 s)
before it takes the column down for that.

`follow.log`: `lyrics-joined`, `lyrics-carried-on` (`measured`), `lyrics-went-back`, `lyrics-parted` (`why`).
Tests in `~/mild-lyrics-archive/tests/`: `test_lyric_join.py` (`renderers`, `moments`, `rules`, `dropped`,
`hands`), `test_join_scroll.py`, `test_join_colours.py`.

## 2026-12-25 — Both songs' lines in time order while both are sung

The next song's lines all stood below this one's last line and credits. With several lines of this song left in the
fade, the next one was sung out of sight: Highway 95 pt.2 has four lines to go when FEAR's first one starts.

`woven` orders the column: up to song a's last line, both songs' lines by when they start, ad-libs beside their
own line (`blocks`); then the credits between the songs; then the rest of b's. When b starts to sing after a's last line
does, the order is what it was. The first song's credits still follow its last line. Starts rise down the
whole column now, so what picks the line to scroll to works as within one song, the pinned renderers' too.

`at_a` and `at_b` say where each song's lines are (`own`, `place` and `is_b` ask them); nothing may take b's lines to
be those from `n` on. When the order changes (going up, a clock measured otherwise, lyrics made again),
`_renumber` puts lights, boxes and the renderer's own state (`take_lines`) onto the new places. A line new to
amll's column is put at its place, not swung to it.

**Unloading** takes one more frame: a's last line past the top, b's lines standing among a's are out of sight too, so
they first go below a's (`apart`), at the same total height, and a goes the frame after as before. Every
frame is then what it would be had the first song stayed (0.0 px, six renderers, credits at the foot and on top).

`lyrics-joined` in follow.log has `among`: how many of b's lines stand above a's last. Test: `test_join_among.py`
(`order`, `column`, `pinned`, `changes`; `film` draws the two songs above from the kept lyrics).

## 2026-12-25 — What a frame of the joined column costs

With both songs sung in view, up to four lines are lit at once (this song's line, its ad-libs, the next song's), and
frames took about a third longer than one song's: follow.log's `video-rate` gave 101 to 147 paints a second in the
column against about 220 out of it. Two parts to it:

- **The column's own upkeep**, there even when paused: every line's spring swung, the playing song's boxes and the credit
  faces listed again on each of the four entries a frame, the sung lines looked for three times. Now amll puts
  lines a window out of sight at their place (as in a very long document), and `rects_own`, `faces_with` and
  `Join.sounding` keep their answers until what they are made of changes.
- **Held words**, any song's: every letter had a gradient pen, and a gradient pen is a new picture and a texture upload
  each frame. Now only a letter whose ink the fill's edge is crossing has one (`Flow._sung_held`, `ink_of`); one behind
  it takes the plain colour and one ahead is not drawn. The halo cut off at the edge goes as strips of its kept picture
  on the GL engine (`_halo_cut`), as the line glow does; elsewhere `_masked` as before.

Highway 95 pt.2 into FEAR, amll, GL, 1920x1080, a fake 240 Hz clock: 16.2 new pictures a frame became 8.6, and the main
thread's instructions a frame fell by 7 to 15%, below the order with one song after the other from the hand-over
on and still over it for the three seconds before, where one more line really is lit. Against the frames before the
change: at most 8/255 on any pixel, 101 of 107 frames within 3/255.

Tried and left out: a faded held word drawn letter by letter where its letters do not touch. They nearly always do.
