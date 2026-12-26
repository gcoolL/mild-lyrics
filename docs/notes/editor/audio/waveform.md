# `editor/audio/waveform.py`

Comments lifted out of `editor/waveform.py`. Docstrings stayed in the code, and so did tool directives (`noqa`, `pragma`, the shebang).


## 2026-12-26: the strip flickers and shakes while playing, most on the beat lines (even.py)

It looked like redrawing. Nothing is drawn again: 1 spectrogram in 1200 frames, and every frame is the one before it, moved. It
is the moving. At 15 s across 1870 px the strip goes 0.52 px per refresh at 240 Hz. Two things came of that:

- **The rhythm slips.** Rounded to whole pixels it is 0, 1, 0, 1, and every 25 refreshes a step out of turn: 9 Hz, left and right. In
  smooth the same beat runs between crisp and smeared. A 60 fps recording keeps every fourth refresh and looks right.
- **The clock wobbles.** The player's position is off an even line by 1.8 ms rms, mostly 2 to 8 Hz: 0.2 px here.

Tried first: the pictures of smooth blurred 1-2-1, so that crisp and smeared differ less. Far too soft to look at, and the wobble
stayed. Taken out.

Now `Even` draws whole pixels in a rhythm that repeats at 47 Hz or faster (`rhythm`: 1 pixel in 2 refreshes, 2 in 3, 3 in 4 ...), counted
by refreshes of the frame clock, not by the player's. The song's place only corrects it, believed over 0.4 s, by one pixel once it is
0.75 off; past 40 ms it is a seek and taken at once. `Wave._fit` makes the span the nearest that gives such a rhythm: 15 s becomes
15.6, never more than 23% off the zoom asked for, which is kept (`_want_span`) so small zoom steps still add up. Under a frame cap
the frames are counted, not the refreshes.

What an eye following the strip sees left and right (under 45 Hz), with the wobble measured, calculated:

| | before | now |
|---|---|---|
| 240 Hz, 15 s, 1870 px | 0.26 px | 0.00 |
| 240 Hz, 12 s | 0.30 | 0.00 |
| 240 Hz, 5 s, 2300 px | 0.86 | 0.00 |
| 60 Hz, 15 s | 0.36 | 0.00 |

The real editor on its GPU canvas in a private KWin at 240 Hz with such a clock, 2 in 3: only steps of 0 and 1, never more than 0.33 px off an even line.
The words are up to about 1 px from where the song is, 0.3 on average (0.25 before).

Smooth is the same as sharp now wherever there is such a rhythm. It goes between pixels only where one pixel takes longer than 1/47 s,
zoomed far out, and then by the steadied place too. Not changed: a refresh missed because the machine was busy is still a small hold.
A picture drawn anew costs about 14 ms on an idle machine, once per view across; not looked into.

Test: test_strip_even.py.

## 2026-12-26: beat lines solid

They were drawn over the spectrogram, but at 35% (half beats 13%), so its bright parts shone through and broke them up: they looked
to be behind it, and flickered as it scrolled. Now one solid colour, that hue at 50% (25%) over the strip's dark, and two pixels wide:
stepping by one, a line one wide leaves every pixel it was on, and blinks. The second lines (`_grid`) are still under the spectrogram.

On pausing, the lines looked brighter. In smooth they were: between pixels a line was drawn 43 bright on average against 57 at rest. Drawn alike
now; what is left is the screen and the eye, each pixel being lit 17 ms (8 before) as a line crosses it.

**Bursts under a cap.** `Even` first set its last time to the frame's, and lost what was over of a refresh. At a cap that is no whole part of
the screen's rate (195 on 240) every frame counted as one refresh, the strip ran slow and was put right 6 to 8 px at a time, about every
17 frames of a 60 fps recording. It keeps the remainder now. Such a cap still means 1, 1, 1, 2 refreshes a frame.

**Late frames.** Windowed at 240 Hz 17 to 27% of the editor's frames came a refresh late, which is a small shake left and right that comes and
goes with the load. The compositor wants the frame about 2 ms after its callback there, and a paint that begins at the callback misses that.
"Draw ahead" (`frame_ahead`, on by itself) begins them before it: `../../mild-lyrics/drawing/frame_lock.md`. A cap is no cure: at 120
17% came off their turn.

follow.log has a `strip-frames` row every 1000 frames of playing (about 4 s at 240 Hz): how many refreshes each frame came after the last
(`gaps`, all 1 is perfect), and when the strip was painted against its frame's time (`painted_ms`: half, 90%, 99%).

## 2026-12-26: the grid without audio, and the voices' names, kept as pictures

With no audio open the grid was drawn anew every frame, 0.9 of the strip's 1.85 ms; with audio it was on the
envelope's picture already. It has that picture to itself now (`bare` in `_envelope`), in sharp scrolling, and in
smooth while standing still: smooth in motion would filter it between pixels, which it did not. The tags at the
left edge never move and cost 0.36 ms a frame: `_lane_tags` keeps a picture until a name, the height or the look
changes.

| 240 Hz, playing | strip | GUI thread |
|---|---|---|
| no audio | 1.85 -> 0.81 ms | 71 -> 49% |
| audio | 1.02 -> 0.69 ms | 52 -> 45% |

On the CPU at most 2/255 from before, 84 frames each at 100% and 125%, three scroll modes. On the GPU the grid's
lines are one pixel wide where some came out as two faint ones, and the names sit 1 px lower, as the CPU has them.
What is left is `_blocks_kept`, 0.4 ms.

## 2026-12-25: the height setting, and the folded strip

"Waveform height" only set the strip's maximum. The strip had no size hint and the line list takes all the stretch, so it was
always drawn at its minimum, 120 px, whatever the setting said. `Wave.set_tall` now makes it the size hint: the strip is that
tall wherever the window has the room, and a short window squeezes it to the lowest setting's height before the window has to grow.
The default went from 210 to `TALL`, 120: what everybody was in fact seeing.

The strip was cut at 40% for the picture (waveform or spectrogram) and 60% for the word blocks, so most of any extra height went to
blocks that had enough. The lanes now take the room they need (`_lane_room`: `LANE_ROOM`, or 24 px a lane) and the picture has the rest.
At 120 px nothing moved; at 320 the picture is 248 px and not 128. Lanes past the third add their room to the setting
(`_tall_for`), up to 420 px, so a song of many voices has the same picture and every step of the slider shows.

A spectrogram is laid out apart from the waveform (`_spec_box`). It starts under the line of times (`TIMES`), which it used to cover, and is
`spec_share` ("Spectrogram height", 50%) of the whole strip; the lanes take what is left. The picture alone is counted, not the times
or the ticks under it. The share gives way only where a lane would fall under `LANE_LEAST` (18 px): four voices at 85% of 350 px get 72%.

Folded, the strip was still as tall as the two-row timing pad beside it. The pad goes into one row then (`SyncPad.set_slim`), and back
into two where the window is too narrow for five keys side by side (`Modes._fit_pad`, on every resize). Its minimum width stays that of the
two rows, or a window folded wide could never be narrowed again. Test: `test_wave_height.py`.


## module level

**line 66** — before `LANES = 4`

> How many rows the lead voices and the backing voices each get before
> everything past the last one has to share it. Backing voices need more, not
> fewer: a song answers itself with two or three ad-libs at once far more
> readily than it sings two lead lines at once.


## `envelope`

**line 94** — before `fd, name = tempfile.mkstemp(prefix="mild-editor-peaks-", suffix=".wav")`

> A name of its own. A fixed one meant two editors decoding at the
> same time read each other's half-written file.


## `Wave.__init__`

**line 154** — before `self.vocal = None`

> The vocal view: a picture of the separated stem, the landmarks it
> offers, and whether either is on. All three are None until somebody
> asks -- separating a song is half a minute, and the strip has to be
> useful before then.

**line 161** — before `self.claimed = None`

> Which marks the document can account for, from `ops.claims`. Set by
> the window, because deciding it needs the document and this widget
> only draws. None means "not worked out": everything is drawn as
> though it were usable, which is what the strip did before there was
> a distinction to draw.


## `Wave`

**line 293** — before `OVERDRAW = 3`

> How many viewport-widths of audio the cached picture covers. Following
> the playhead scrolls the view every frame, so a picture drawn to fit
> the viewport exactly is stale the moment it exists; one drawn wider is
> blitted at an offset until the view walks off the end of it.


## `Wave._envelope`

**line 329** — before `at = self.view_at - (span - self.span) / 2.0`

> Centre the strip on the view, so scrolling either way has room.


## `Wave`

**line 363** — before `TOP, BOTTOM = 0.055, 0.385`

> The band the picture lives in: under the time labels, down to the rule
> the blocks hang off. The same room the envelope uses, so turning the
> vocal view on does not move a single syllable on screen.


## `Wave._paint_vocal`

**line 383** — before `gut = max(6.0, (y1 - y0) * 0.13)`

> A gutter under the picture for the ticks. They used to be stubs off
> the floor of the band, drawn over the low mel bands -- which are
> the loudest part of a vocal and so the brightest part of the
> picture, and a thin orange line over that is invisible. Given a
> strip of their own they are always readable, and the picture loses
> eight pixels it was not using for anything.

**line 394** — before `cx0, cx1 = max(0.0, sx0), min(float(img.width()), sx1)`

> Only the part of the song that exists; the rest stays background
> rather than being smeared out of the first or last column.


## `Wave._paint_flux`

**line 443** — before `tall = (y1 - y0) * 0.42`

> Hung from the TOP of the band, not stood on the floor of it. A sung
> vocal puts nearly all of its energy in the low mel bands, which are
> the bottom of this picture and the brightest part of it, so a thin
> line drawn there is competing with the loudest thing on screen. The
> top bands are almost empty; a trace hanging into that space is
> legible without anything having to be dimmed to make room for it.


## `Wave._paint_marks`

**line 511** — before `p.setPen(QPen(T.q(T.BACK, 150 if spoken else 60), 1))`

> An entrance earns a line up through the picture as well:
> it is the only mark founded on silence rather than on a
> jump in the spectrum, and it is usually the one somebody
> is actually looking for.


## `Wave._pack_rows`

**line 611** — before `lanes[k] = cap - 1`

> Everything past the cap shares the last lane. It is a
> floor, not a choice -- the strip scrolls instead, so
> the cap only bites on songs that would need more rows
> than a screen has pixels for.


## `Wave.mouseMoveEvent`

**line 832** — on `            self._grab = None`

> the document moved out from under it


---

## Unsynced words on the strip (2026-10-26)

The cursor line's untimed words used to be drawn at `top - 1.4 * lane`,
which is above the widget for one lane at any height, so the row was never
seen. They now sit in a row just above the lanes, on a dark fill so they
read over the envelope or the spectrogram, each voice's run apart and
clamped onto the strip when the line's own start is out of view.

Grabbing one of them takes its voice's whole unsynced run (`_run`): the
line is synced against the picture, so one word placed alone would be
dragged six times. The run is laid out contiguous at the song's pace (the
median timed syllable, 0.08-0.8 s, `PACE` when nothing is timed), the held
word under the pointer, the run's start snapping to the playhead; shared
edges then move pairs, so the fit is done by dragging edges.

## Ctrl on a shared edge (2026-10-26)

A shared edge dragged with Ctrl held moves one word only, and which one is decided by the first move of 3px or more: towards the left word, its end comes in; towards the right word, its start does. After that the edge cannot go back past where it started (`_keep`), so the gesture opens a gap and never overlaps the other word. On such an edge Ctrl is taken off `press_mods`, so the press does not toggle the word in the picks. The right button still splits by the pointer's side at the press (`mousePressEvent`). Checked offscreen on Rap God (bench `ctrledge.py`).

## Ad-libs drawn over their line while being timed (2026-10-26)

`_packing` is kept until `_stamp` changes, and the stamp was each line's span and its count of backing groups. An ad-lib timed inside its lead line's span changed neither, so it never got a lane of its own: `pack["where"]` had no entry for it, and it was drawn in lane 0, over the lead. The stamp is now every voice's own span. Found on Save Me Tonight line 20 (bench `adlib2.py`): after the fix the timed word drops to the backing lane.

## Lift — 2026-10-25

Docstrings shortened in `editor/waveform.py` on 2026-10-25. The full text of each is kept here under its function's name; the line numbers are that day's, after the shortening.

### module docstring

**line 1** — the module docstring

> The strip of audio the syllables are dragged around on.
>
> Two rows, because a line has two kinds of voice in it: the lead across the
> middle and any backing groups under it. Everything in view is drawn from the
> document, so a block is never a copy of a syllable that can fall out of step
> with the one being edited -- it IS the syllable, painted where its times say.
>
> The envelope behind them is a mono RMS at 100 Hz, which is enough to see a
> vocal attack and cheap enough to compute on a whole song at once. It is here
> to show WHERE the singing is, not to be traced.
>
> There is a second picture behind them now, off until it is asked for: the mel
> spectrogram of the DEMUCS VOCAL, from `vocalmap`. This module used to say a
> spectrogram was the wrong picture on principle, because hand-placed timings do not
> sit on the attack a spectrogram shows. That was measured on the MIXTURE, and
> on the mixture it is right -- the loudest attack in a bar is a snare. On the
> separated vocal it is not: 251 hand-placed word starts sit a consistent
> -0.028 s from the stem's flux attacks with a spread of 0.040 s, against
> 0.070 s on the mixture. So the vocal view is offered.
>
> What is NOT offered is snapping to it. That was built, measured and taken
> out: the same word sung again in the same song gets a mark in some repeats
> and not others, and where it does the offset moves by up to 130 ms. See
> `ops.consistency`. The picture is here to be READ -- by somebody who knows
> which of two adjacent syllables an attack belongs to, which no rule over
> unlabelled attacks does.

### `_levels`

**line 53** — from the docstring, `def _levels(path: str, hz: int):`

> (rms readings, frames, rate) of a file, read a couple of thousand
> readings at a time.
>
> The whole song used to be decoded in one go -- stereo, as float32 -- then
> averaged to mono and squared, so its peak was about three times the
> decoded size: 130MB for four minutes at 44.1kHz, 320MB for ten. A block
> at a time is a few megabytes whatever the length, and every reading is
> the same sum over the same samples, so the answer is the same to the bit.

### `_peaks`

**line 103** — from the docstring, `def _peaks(trace, lo, hi):`

> The largest reading in trace[lo[i]:hi[i]] for every i, 0 where that is
> empty.
>
> One reduceat over the ranges laid end to end -- start, stop, start, stop --
> keeping every other answer, because the ranges of neighbouring columns
> overlap when the view is zoomed in past one reading a pixel and a
> partition would not do. One extra element at the end lets a range stop
> at the last reading.

### `_corner`

**line 118** — from the docstring, `def _corner(r) -> tuple[float, float]:`

> The corner radius for a word's block, as (x, y).
>
> One radius for every block in the strip -- the same one the chips in the
> line list use, so a word is the same shape wherever it is drawn -- and
> never more than half the block, because a block is as wide as its word is
> long and a sixteenth-note "a" is a few pixels. Asking for a fixed radius
> on those is what made the corners look uneven: Qt quietly clamps it to
> what fits, so a long word came out square and a short one came out a
> pill, from the same number. Clamping it here means every block is as
> round as it can be up to one limit, which is what reads as even.

### `Wave.set_pos`

**line 202** — from the docstring, `def set_pos(self, t: float, playing: bool) -> None:`

> Move the playhead, and repaint if that moved anything.
>
> Called thirty times a second, paused or not, and a paused strip
> repainted every time -- the grid, the blocks, every lane -- to draw
> what was already there. Everything that changes the picture asks for
> its own repaint, but some of them only ever relied on this one, so a
> strip nothing has moved is still repainted every STILL_REPAINT
> seconds: late, at worst, and never wrong.

### `Wave._columns`

**line 281** — from the docstring, `def _columns(self, W: int, at: float | None = None,`

> One loudness per pixel column, cached until the view moves.
>
> The strip is repainted thirty times a second to move the playhead, and
> the picture behind it only changes when the view scrolls or zooms --
> so it is worked out once per view rather than once per frame. Taken as
> the LOUDEST reading inside each column, so zooming out cannot hide a
> short attack between two samples.

### `Wave._envelope`

**line 309** — from the docstring, `def _envelope(self, p, W: int, H: int) -> None:`

> The picture behind the blocks, drawn once per view and then blitted.
>
> It is one line per pixel column -- upwards of twelve hundred of them
> on a wide window -- and it was being redrawn on every one of thirty
> frames a second to move a playhead that does not touch it. The
> picture only changes when the view scrolls or zooms or the window
> resizes, so that is when it is drawn; the rest of the time this is a
> single blit, which is the difference between the strip keeping up and
> not.

### `Wave._paint_vocal`

**line 368** — from the docstring, `def _paint_vocal(self, p, W: int, H: int, at: float | None,`

> The separated vocal's spectrogram, and what it offers to snap to.
>
> Drawn straight out of the QImage `vocalmap` built once for the song --
> one column per 10 ms of audio, scaled to whatever the view is showing.
> Qt does the resampling, which at a two-minute zoom means columns are
> dropped; that is the right trade here, because the picture is being
> read for its shape rather than measured, and the landmark ticks on top
> of it are the thing that must not move.

### `Wave._paint_flux`

**line 400** — from the docstring, `def _paint_flux(self, p, W: int, at: float, span: float,`

> Energy arriving, drawn over the picture as a trace.
>
> The spectrogram is a picture of LOUDNESS and a word start is not
> loudness, it is a change in it -- which is why word starts are so much
> less obvious in it than line starts, where the vocal goes from nothing
> to something. `vocalmap.flux` is the same audio differenced and read
> against its own neighbourhood, and it stands three times above its
> background at a hand-placed word start where the picture manages 1.4.
>
> MAX over the columns a pixel covers, not their mean. A whole song in
> the strip is twenty columns to the pixel and an attack is one or two
> of them; averaging is how you make a trace that is smooth and says
> nothing. The peak is the whole point, so the peak is what is drawn.
>
> Over the mel rather than in a lane of its own: the two are the same
> moment in the same audio and reading them side by side means looking
> away from one to check the other. Kept faint, and only as high as a
> third of the band, so the picture underneath is still legible.

### `Wave._paint_marks`

**line 430** — from the docstring, `def _paint_marks(self, p, W: int, at: float, span: float,`

> Ticks where the vocal starts and stops something.
>
> Four distinctions, because the marks are not equally believable and
> the eye is the only thing here that can tell a `sane` from a `she`:
>
>   * an ENTRANCE -- the vocal arriving out of real silence -- gets a
>     full-height line. It is the only kind founded on silence rather
>     than on a jump in the spectrum.
>   * an attack the document can account for gets a solid stub.
>   * an attack that TWO syllables are both near, or that none is,
>     gets a dotted stub -- see `ops.claims`. Drawn apart so that a
>     mark sitting between `sane` and `she` looks like the ambiguity
>     it is rather than like evidence.
>   * a NOTE -- the pitch stepping rather than energy arriving -- gets
>     a short, dim stub. There are more of these than of anything else
>     and they are the least founded of the three kinds, so they are
>     drawn as the hint they are; on a chopped vocal they are also the
>     only marks there are, and then the row of them is the picture.

### `Wave._stamp`

**line 511** — from the docstring, `def _stamp(self):`

> Enough of the document to know when the packing is stale.
>
> The times and the shape, nothing else. Packing the whole song is not
> expensive once; it was expensive because it ran on every one of
> thirty frames a second, along with everything else this used to
> recompute per frame.

### `Wave._packing`

**line 521** — from the docstring, `def _packing(self) -> dict:`

> A lane for every voice: the lead, the duet and the backing in
> lanes of their own, and as many of each as it takes.
>
> Voices overlap -- a duet answers before the other singer stops, an
> ad-lib is sung over the words it answers, and one hand-timed file has
> twenty-five of them -- and there is no limit on how many can sound at
> once. So each kind is packed the way a calendar packs appointments,
> with no ceiling: a second backing vocal over the first gets a second
> backing lane, not a place on top of it. The lanes were capped at four
> before, and a fifth voice was drawn over the fourth.
>
> Packed over the WHOLE song rather than over what is in view: a lane
> worked out from the visible lines changes as you scroll, and a block
> that jumps to another row while you are reaching for it is worse than
> one drawn a little lower than it needs to be.

### `Wave._rows`

**line 640** — from the docstring, `def _rows(self, g) -> dict:`

> A row per syllable that is still sounding when the next begins.
>
> The same packing the lines get, one level down. Syllables inside a
> line overlap on purpose -- a word held over the ones after it, a
> rapped line whose breath carries through -- and drawn on one row the
> held word is buried under the words it rings over: it cannot be read,
> and its right edge cannot be grabbed to say how far it rings, because
> the chip on top of it answers the pointer first.

### `Wave._syl`

**line 746** — from the docstring, `def _syl(self, i: int, voice: int, k: int):`

> The syllable a grab names, or None if it is no longer there.
>
> A grab is held across mouse moves, and the document can change under
> it -- an undo, a line the model just retimed, a word deleted from
> another pane. Indexing doc.lines[i].groups()[v].syls[k] raw then
> raises inside a Qt slot, which takes the drag down with it and leaves
> the edit half applied.

---

## Earlier lift — 2026-08-23

Comments lifted out of `editor/waveform.py` on 2026-08-23, before the work that followed. They are not in the code any more, so they are kept here as they were; the line numbers are the ones that code had then.

### module level

**line 39** — on `EDGE = 4.0`

> px either side of a boundary that grabs it

**line 40** — before `ANCHOR = 0.35`

> Where "now" sits while the strip is following. Fixed, and the audio slides
> under it: a playhead that drifts across the window and then jumps back is
> two different motions to read, and the jump lands exactly when you are
> trying to place something.

**line 45** — before `LANES = 3`

> How many lines sounding at once the strip will draw side by side before it
> starts sharing the bottom lane.


### `Wave`

**line 91** — on `    follow_changed = pyqtSignal(bool)`

> the strip stopped following itself

**line 92** — on `    moved = pyqtSignal(int, int, int, float, float)`

> line, voice, syl, a, b

**line 93** — on `    picked = pyqtSignal(int, int, int)`

> line, voice, syl


### `Wave.__init__`

**line 104** — on `        self.view_at = 0.0`

> left edge, seconds

**line 105** — on `        self.span = 12.0`

> seconds across the widget

**line 109** — before `self.shown: list = []`

> (line, voice) pairs being worked on, drawn brighter. Pairs, because
> a backing voice is selected apart from the line it answers.

**line 112** — on `        self._drawn: list = []`

> (line, voice, syllable, rect) as painted

**line 115** — on `        self._grab = None`

> (line, voice, syl, which, grab-offset)


### `Wave.set_pos`

**line 137** — before `self.view_at = t - self.span * ANCHOR`

> Every frame, playing or not: the anchor is where "now" is, so a
> seek, a nudge and a tap all leave it in the same place.
>
> Except mid-drag. Scrolling the ground out from under a syllable
> somebody is holding is the one time a moving view is worse than
> a still one.


### `Wave.paintEvent`

**line 171** — before `for width, alpha in ((7.0, 26), (4.0, 46)):`

> A soft glow around it: at speed, a 1px line in a busy strip is
> genuinely hard to find, and this is the thing being watched.


### `Wave._grid`

**line 180** — before `step = 1.0 if self.span <= 20 else (5.0 if self.span <= 60 else 15.0)`

> A tick every second while the view is close in, every five or ten as
> it opens out -- the point is to be able to read a time off it, which
> a wall of unlabelled lines does not help with.

**line 185** — before `for a, b in ((self.view_at, 0.0),`

> Now that the view may run before the song starts and past its end,
> shade what is outside it. Without this the empty ground reads as a
> silent passage rather than as the edge of the recording.

**line 199** — before `if t >= 0 and (not self.length or t <= self.length):`

> No label outside the song: floor division made those read
> "-1:58" for a second and a half before zero.


### `Wave._columns`

**line 219** — before `step = self.span / max(W, 1)`

> Keyed on the view rounded to a PIXEL, not to a fraction of one:
> while following, view_at changes every frame, and a key finer than
> the thing being drawn would miss the cache on every one of them --
> and shimmer, because the columns would resample sub-pixel.

**line 235** — before `inside = (raw[:-1] >= 0) & (raw[:-1] < len(self.env))`

> Columns outside the song are empty, not a smear of its first or last
> sample -- which is what clipping alone would draw once the view is
> allowed to run past either end.

**line 242** — before `got = np.maximum.reduceat(self.env, starts[keep])`

> reduceat over the run each column covers: one pass over the
> envelope instead of a slice per pixel.

**line 245** — before `cols[keep] = got`

> reduceat runs each segment to the NEXT start, which is right
> everywhere the columns touch and too long only at the end.


### `Wave._envelope`

**line 253** — before `p.setPen(QPen(T.q(T.FAINT), 1))`

> An empty strip that says nothing looks broken. It is not: there
> is simply no sound here to draw yet.

**line 264** — before `grad = QLinearGradient(0.0, mid - amp, 0.0, mid + amp)`

> A gradient rather than a flat colour: the loud middle of the band is
> where the singing is, and the fade off it keeps the strip from
> competing with the syllables drawn below.


### `Wave._lanes`

**line 323** — before `lanes[i] = LANES - 1`

> More voices at once than there are lanes: share the
> last one rather than drawing off the bottom.


### `Wave._blocks`

**line 349** — before `self._drawn = []`

> Recorded as they are drawn, and hit-tested against the same list:
> the geometry cannot then disagree with itself.

**line 361** — before `if self.cursor is not None and 0 <= self.cursor[0] < len(self.doc.lines):`

> The untimed pieces belong to whatever is being worked on, not to
> every line at once -- forty loose rows would bury the strip.


### `Wave._group`

**line 385** — before `fill = T.q(T.CHIP if voice == 0 else T.BACK, 90)`

> Every line is drawn; the ones being worked on are the ones
> that stand out. Everything else is context.


### `Wave.mousePressEvent`

**line 466** — before `self.seeked.emit(max(0.0, self.t_of(x)))`

> Seeking does NOT stop following. It used to, and the checkbox was
> never told -- so one click in the strip left the box ticked, the
> view pinned, and no way back except toggling it twice. A click here
> asks to go somewhere; following is about what happens after.


### `Wave.wheelEvent`

**line 503** — before `if self.follow:`

> Scrolling the view sideways IS "let me look somewhere else", so
> it does stop following -- and says so, out loud, so the checkbox
> and the behaviour cannot disagree.

## 2026-12-09 — The blocks kept as a picture (setting "wave_scroll")

The person asked why the editor cost ~1.4 cores at 240 fps when it draws so
little. Profiled while playing NF - FEAR (rap, dense), about 40% of the GUI
thread's busy time was `_blocks`/`_group`. The strip scrolls with the song,
so every frame redrew every block and its label from Python.

Now (`wave_scroll`, Settings > Display) the blocks are drawn once into a
picture OVERDRAW views wide, like the envelope always was, and slid:

- "sharp" (default): everything that belongs to the song is drawn for a view
  on the device-pixel grid (`_on_grid`), so the envelope, the blocks' picture
  and the time grid all step by whole pixels together. The playhead is
  drawn for the true view and stays still on its anchor.
- "smooth": the pictures are drawn between pixels, filtered (a little soft),
  while the view moves; standing still it is sharp, pixel for pixel.
- "redraw": as before, every block every frame. The envelope keeps its old
  integer blit.

The picture is drawn again only when what is on it changes. The key is
M.rev(), size, zoom, dpr, lanes, chosen/shown, the look and the colours. It
is also redrawn when the view leaves it: about once per view width of
playback. The blocks that light up (under the playhead, and the cursor's)
are cut out of it with a clip region, then drawn over it every frame by the
same `_box`. So are the blocks within a pixel of them, all in the order they
were drawn, because a block's edge is drawn half outside it and the edges it
shares have to overlap as before. A block being dragged draws as it goes
(`_grab`).

`_drawn` holds only what was drawn live. Hit tests go through `_rects()`,
which adds the kept blocks moved to where the picture was laid. In kept modes
the time grid is drawn into the envelope's picture, under the envelope as it
was.

Checked offscreen against "redraw" at three views, with the playhead in a
block, the cursor on another and one chosen. The hit-test rects matched. At
most 275 pixels of 321,600 differed, by at most 19/255 (blending through a
picture). The exception is grid lines that fall exactly on a pixel boundary,
which can land 1px over. Smooth standing still = sharp, 0 pixels. Paint
(raster, offscreen) 3.8 -> 1.4 ms.

In the real editor at 240 fps (forced; the monitor had fallen to 120Hz after
a hibernate):

| mode   | main thread | process     |
|--------|-------------|-------------|
| redraw | 75-79%      | 1.48-1.53   |
| sharp  | 57-61%      | 1.10-1.20   |
| smooth | 61%         | 1.16        |

Sharp held 239 fps where redraw got 235. Sharp with the 120 cap: 36%, 0.66
cores. What is left is mostly Qt and the driver (~48% of the busy time in
main's own frame), the per-frame position (~7%), lane tags, glass layout.

Backups `*.before-1209wavecache` (this file's module, app.py, settings.py).

Taps redraw the picture (every edit bumps M.rev). The harness's taps were
timed like a perfect tapper, at each next word's start in sharp mode. Each
tap's `fire` took ~1.1ms and the redraw ~3ms (max 5.8). Alternating 15s
phases at 120Hz gave 116.5-118.6 fps with taps and 119.9 without, with no
wait over 31ms either way. An earlier tapping run showed 60-140 fps, but
Spotify had been opened on the machine meanwhile. A no-tap phase disturbed
the same way showed the same drop, so it was not the taps.

## 2026-12-10 — Whole pixels feel like 112 fps; smooth settles; grid rounded

The user reported that sharp looked "slightly shifted", with the waveform
"especially" not looking right, and that the strip still felt below 240 fps.
Measured through the GPU path, with Qt's GL engine into a 4x multisampled
FBO as GpuCanvas._paint_straight does, and no window. The strip was 1340px
showing the default 12s: 112px/s, so 0.47px a frame at 240fps.

| mode | waveform moves on | word boxes move on | edge contrast |
|---|---|---|---|
| redraw | 112 of 240 frames (its picture was always laid at whole pixels) | 240 | 4.15 / 4.11 |
| sharp | 112, in 8.3ms / 12.5ms gaps | 113 | 4.45 / 4.08 |
| smooth | 240 | 240 | 3.62 / 3.50 (about 19% softer while moving) |

So whole-pixel scrolling updates the picture only as often as the strip
crosses a pixel: unevenly, about 112 times a second, whatever the frame rate.
The waveform has always moved this way. Sharp extended it to the boxes and
the grid.

- **Smooth** now counts as moving for SETTLE_S (0.25s) after the view last
  moved. Before this, an extra paint at the same view (a tap's refresh, a
  hover) snapped the strip onto the pixel grid for one frame. A single-shot
  timer paints it sharp once it has stood still.
- **The grid's x is rounded to 1e-6px.** On whole-pixel positions, float
  noise put a line and its label a pixel to either side, differing between
  pictures and views. The CPU-path comparison had crossed its threshold at
  662px with a worst of 118; it is now 71px with a worst of 19.
- **GL engine vs raster.** The kept pictures are drawn by the raster engine.
  Through the GL engine they differ from redraw by at most 35/255 at matching
  views: text and box edges, and grid lines crisp instead of soft.

Tests are in the session scratchpad: test_wave_gl.py, test_wave_motion.py
and test_smooth_settle.py.

## 2026-12-12: Scrubbing the playhead

*What is heard under it was made anew on 2026-12-26: [scrub.md](scrub.md). The motion, the grains and the
constants below are the ones before that.*

You can now drag on the strip anywhere off a word, with the left button, or
with the right button anywhere but a word's edge. The playhead follows the
pointer. Before this change a press seeked once and dragging did nothing.

- **Seeks are throttled** to one every `scrub_every` seconds. The last one
  waits for a single-shot timer, and the spot where you let go is always sent.
  App `_scrub_pace()` sets 0.05s for a local file and 0.25s for Spotify,
  which seeks through its client.
- **The playhead holds while you scrub.** `set_pos` keeps `pos` at the
  pointer's time even while the player still reports the old place, and
  following stays off, or the anchored view would run the strip away under
  the pointer. On release the view jumps back to follow.
- The `scrubbed` signal, declared earlier but never emitted, now fires with
  each seek sent. Nothing listens to it yet.
- Times are clamped to [0, length].

Backups: `waveform.py.before-1212scrub`, `app.py.before-1212scrub`.
Offscreen test: the session scratchpad's test_scrub.py.

### Later on 2026-12-12: you hear the song while scrubbing (editor/scrub.py)

The user reported that scrubbing played no audio. The cause: on the ffmpeg
engine every seek starts a new decoder and then waits out the output delay,
so seeks every 50 ms are never heard.

For a local file, a scrub now goes through `Scrubber` instead of the player.
The heard file (`player.heard()`) is decoded once into memory: mono int16 at
48 kHz, about 6 MB a minute, which took 0.1 s for a 2.5-minute flac. The
decode is started when the waveform is ready, or by the first scrub. That
first scrub still seeks the old way, since the decode is not done yet.

While you scrub, its own QAudioSink thread plays 5 ms blocks, keeping about
35 ms queued:
- **Pointer moving:** the song plays at normal speed from the pointer.
- **More than JUMP (0.12 s) away** (a fast drag, a drag backwards, or a drag
  slower than the song, so the sound ran ahead): the sound cuts to the
  pointer, with a 5 ms fade out and in.
- **Pointer still for IDLE (0.15 s):** the sound fades out.

App `_scrub_began` pauses the player if it was playing and sets
`wave.scrub_seeks = False`. `_scrub_ended` seeks to where you let go and
resumes playback if it was playing. Spotify keeps the throttled seeks.

The strip gained the signals `scrub_began` and `scrub_ended`. `scrubbed` now
fires on every pointer move (it was every seek sent).

Output device and volume: those of `player.out`, read when a scrub starts.

Not tested by ear. Tested: the decode, the block logic with a fake owner,
starting and stopping the sink at volume 0, and starting the editor
offscreen. Scratchpad: test_voice.py, test_scrub.py.
Backups: the earlier `.before-1212scrub` copies cover app.py and
waveform.py, and scrub.py is new.

### Later still on 2026-12-12: scrub audio follows the pointer (Spicy Lyrics' way)

The user reported that the snippet version "continuously replays the track,
instead of following the playhead directly", and pointed at
tool.spicylyrics.org's spectrogram as the model. Its audio.worklet scrub
voice was read, and `Scrubber` is now a port of its motion with its
constants. The snippet version is gone, and the module docstring explains
the motion.

What it does: pointer events are timestamped, and the speed asked for comes
from the last two events, at most 8x. The played speed follows that over
50 ms, and the play position is pulled onto the pointer over 150 ms (40 ms
once stopped). The pointer counts as stopped after 1.5x the recent gap
between events, kept between 60 and 250 ms. Loudness follows speed: silent
below 0.02x, full from 0.25x. More than 0.25 s off, the sound fades over
12 ms and jumps.

Their default also preserves pitch, through Signalsmith Stretch in WASM.
This port is their preserve-pitch-off mode: plain resampling, so the pitch
follows the speed. A pitch-preserving version would need `python-stretch`
(PyPI, a Signalsmith binding), which is not installed.

Tested: simulated pointer events at 125 Hz gave played speeds of 1.00,
0.50, -2.00 and 3.00, with the sound behind the pointer by speed x 50 ms.
Held still, it is silent. A 5 s jump lands. Also tested: the silent sink,
and starting the editor offscreen. Scratchpad: test_tape2.py.

### Keeping the pitch while scrubbing (WSOLA), and two settings

The user OK'd installing python-stretch (a Signalsmith Stretch binding) for
Spicy's pitch-keeping mode. Tested, it turned out unusable for live scrub. It
only works on whole buffers: fed as a stream, the pitch wandered and the level
reached 1.4-1.9 at 2x, even in one-second chunks. So it was uninstalled
again, and the pitch is kept by a small WSOLA in `Scrubber._granular`:
32 ms Hann grains, half overlapping, each start moved by up to 4 ms to best
match the last grain run on. This is not a project dependency.

Test with a rising tone (300 + 20 Hz/s), heard pitch against the song at
the play position: 1x 711/713, 0.5x 720/720, 2x 744/747, -1x 737/736 Hz.
Level steady. Resampled mode gives 0.5x 361 and 2x 1488 Hz, as it should.
It costs 16 ms of CPU per second of sound. Scratchpad: test_pitch.py.

Settings, Audio (settings.py, backup `.before-1212scrub`):
- "Hear audio while scrubbing" (`scrub_audio`, default on). Off, a scrub
  only seeks.
- "Scrubbing keeps the pitch" (`scrub_pitch`, default on). Off, it is the
  resampled, tape-like sound.
Both are read when a scrub starts.

### Louder at slow drags

The user found scrubbing "sometimes a bit inaudible". Measured with a 0.1x
drag: 28% loudness, because Spicy only reaches full loudness at 0.25x. With
uneven pointer events (4-90 ms apart), 12% of the time was nearly silent,
because a gap over 60 ms counted as a stop. With the pitch kept, slow is
easy to make out, so three constants now differ from Spicy's:

| constant | was (Spicy's) | now |
|---|---|---|
| QUIET | 0.02 | 0.005 |
| LOUD | 0.25 | 0.05 |
| HOLD_MIN | 0.06 s | 0.12 s |

Now both cases are at full loudness and never near silence, and the
pointer held still is still silent. Scratchpad: test_loud.py.

### G while scrubbing; no playing under a scrub

The user reported that G (Commit) while scrubbing put the word in the wrong
place, and that the song could be started during a scrub.
- Taps (`fire`) and `now()` take `wave.scrub_at`, the playhead's time while
  you scrub, without tap lag. The paused player's old position was used
  before. Attack snapping is skipped for a scrubbed tap: the word stays
  where it was put.
- `toggle()` refuses while you scrub ("let go of the playhead to play").
  That covers the play key, the play button, MPRIS, and the replays and
  drag sync that start playback through it.
- A local song is now paused for every scrub, including when the scrub
  sound is off or the file is not decoded yet. It resumes on release if it
  was playing. Spotify still plays during a scrub, since its seeks are how
  a scrub is heard there.
Scratchpad: test_app_scrub.py.

### 2026-12-15: scrubbing can be turned off

"Scrub on the waveform" (`wave_scrub`, Settings > Audio, default on) sets `Wave.scrubs`. Off, a press off the words is one plain `seeked`: the song is not paused, a drag does nothing, and the song is not decoded for the scrub sound when it is opened. Dragging words is `wave_drag`, as before.

## 2026-12-24

The kept envelope picture was told apart by the number of readings and the length, so
another file of the same length showed the last one's shape. It now holds the envelope
and the map it was drawn from and compares them with `is`.

The coloured picture and its map (some 9 MB a minute of song) are let go once neither is
the open song's and no picture is shown.

The envelope's columns go to Qt in one `drawLines`: 9 to 5 ms for a 1600 px strip, every
pixel the same at scales 1, 1.25 and 2.

## 2026-12-26: a seek zapped left and right

After a seek or a resume the player is "playing", but its place stands until the sound comes: 60 to 110 ms with a file,
130 ms with Spotify. `Even.place` ran its rhythm on through that. 40 ms ahead of the song it took the difference for a seek,
put the strip back and began again: 6 px back at about 50 and 95 ms after every seek (12 s over 1870 px, 240 Hz).

- A song said to be at the very same place at a later frame stands: the strip stands with it, and its rhythm starts anew
  there when the song moves. The same frame painted twice is not that.
- For that the place has to be the very same: `frame_pos` added the frame's lead (0 to 4 ms, another one each frame) to a
  song that stood, which also shook the playhead, the words' preview and the sync bar by up to a pixel. The players now say
  where the song is at a frame's time themselves (`Player.place(ahead)`), and move it on only while it moves.
- A strip ahead of the song waits a step of its rhythm for it. It used to step back a pixel, once or twice in the first
  second after a seek.

The real editor in a private KWin at 240 Hz, a file through the real engine to a private output, 8 clicks on the strip, a
nudge and a resume: 18 steps back before, none after. Tests: test_strip_even.py.
