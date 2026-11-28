# `mild-lyrics/desktop_strip.py`

## 2026-11-15 — desktop lyrics

Home ▸ Desktop lyrics (`home_strip`, off by default), also a tick in the
tray menu. A second window over the desktop: the sung line at 48 px with a
fill that follows the syllables, the next line at 28 px and dim under it. No
backdrop, a soft dark edge under the glyphs so it reads on any wallpaper.
Size (small, medium, large) and place (bottom, top) are settings.

It shows whatever the lyrics window shows, for any player: the window's
`lines` and lyric time, the lyric font. Lead lines only; ad-libs, credits and
instrumental dots are left out. A line with no syllables (line-synced) is lit
whole when it starts. A line wider than the strip is drawn smaller, down to
half size, never cut.

The window is frameless, above the rest, takes no focus and no input
(`WindowTransparentForInput`), so clicks reach what is under it. It cannot be
dragged for the same reason; the two places are the choice. It is 80% of the
screen's width, on the screen the lyrics window is on.

On Wayland a window has no say in where it is. KWin is asked by script
(`kwin_place`, as `kwin_keep_above` does) to put it there, keep it above and
leave it off the taskbar, switcher and pager. Other compositors place it
themselves. Measured in a private headless KWin: the frame landed at the
asked geometry, keepAbove and skipTaskbar true.

Cost: each line is drawn once into two pixmaps (unsung, sung) with its
shadow; a frame is two or three `drawPixmap`s with a clip. It ticks at 60 Hz
and does not repaint while paused on a line, or with no lyric. Nothing is
shown while the lyrics window is fullscreen, and it is not made at Memory use
minimal.

Not verified: that clicks pass through on their KWin (the flag is set; no
pointer was driven), and how it looks over a real desktop.

## 2026-11-20 — rework: smaller, dragged by hand, the window's colours

Supersedes the size, click-through and colour parts above.

Size. 30 px sung line, 19 px next at medium (small 0.8, large 1.3). The
sizes are pixels now: `face_font` takes points, which drew the old strip a
third larger than its constants and let the next line run into the sung one.
The rows are laid out from the font's own heights, not fixed multiples.

Colours. The sung fill is the lyrics window's `sung_colour(line)` (white,
picked, or the cover's tint in auto, a duet voice its own); unsung is its
`base_colour` at half opacity, the next line at 0.42. The sung picture gets
a soft halo in its own colour; the unsung one keeps the dark edge that makes
it read on any wallpaper.

Glyphs. `QPainterPath` fills even-odd by default, so a variable font whose
strokes overlap (Outfit) showed white crosses inside letters. The path is
winding-filled and simplified.

Motion. The fill's front is feathered (0.9 em) instead of a hard clip. A
line change takes 0.32 s: the sung line rises and fades, the next grows from
its size into the sung place, the new next comes up from below. A line-synced
line lights over 0.25 s.

Dragging. The window takes input again, but its input mask is only the
words' band, so clicks anywhere else reach what is under it. Over the words
it shows a dark plate and an open hand; a left drag is `startSystemMove`
(the compositor moves it, Wayland included), a hand move where that is not
supported. Right click: Click through, Back to the bottom/top, Size, Hide.
Where it lands is kept as `home_strip_xy`, the centre's share of the screen,
so it survives a resolution change; picking a place clears it.

Wayland tells a window nothing of where it is. The KWin placing script also
connects `interactiveMoveResizeFinished` (KWin 5: `clientFinishUserMovedResized`)
to `callDBus` on a small object of ours on a private bus connection, which
records the spot. Each placing unloads the previous script. Other Wayland
compositors move it but it is not remembered. X11 and Windows read the
position after the move settles (0.4 s). Windows gets no mask: it hit-tests
a translucent window by its pixels already, and a window region would clip
the drawing.

Click through (`home_strip_lock`, a drawer row and a tray tick) is the old
behaviour: `WindowTransparentForInput`, no mask.

Measured: offscreen renders with Outfit Black (no crosses; rows apart; soft
front). In a private headless KWin, placing script loaded, and a `callDBus`
from a KWin script reached the strip and moved its box. Not verified: a real
pointer drag (startSystemMove) on their KWin, X11 or Windows; the plate's
look over a real desktop.

## 2026-11-21 — one width per song

The input mask followed each line's width, so the window was reshaped at
every line change (and a wider line was clipped for a frame until the new
mask landed, since a widget's painting is clipped to its mask). The mask and
the hover plate are now `band()`: the song's widest lead line (as drawn,
shrunk lines at their cap), centred, the full height. Measured once per
`lines` object, size, width and font. A line drawn wider than the band (lines
edited in place) still widens it. Offscreen: a short, a long and a mid line
gave the same mask rect.

## 2026-11-21 — line changes without a freeze

Each line change built three pictures at once (the new sung line, unsung
and sung, and the new next line), and their halos are wide antialiased
strokes: filling a stroke's self-overlapping outline is ~15 ms for a long
line at 30 px, ~34 ms a picture, ~100 ms a change. With the lyrics window
in the tray the strip is what is watched, and it froze at every line.

`draw_ink` is now a generator that yields between strokes. When a line
starts, `ahead` begins the next line's lead-size pictures and the one
after's next-size picture, and `tick` runs one stroke a frame (`step`) while
no change is moving. `ink` finishes a begun one if it is wanted early. A
worker thread was tried first: PyQt holds the GIL through `strokePath`, so
the main thread stalled 27–60 ms in its place.

Measured in a private headless KWin, the real app with a fake 2 s-a-line
song, shown and hidden to the tray: paint max 92–108 → 0.8 ms, frame gap max
~100 → 36 ms, main-thread stalls over 30 ms 5 → 0 per 10 s. Settled frames
are pixel-identical to the old build.

## 2026-11-21 — the panel's rate

Supersedes "It ticks at 60 Hz" above. The strip ticked on a fixed 16 ms
timer, so on a 240 Hz panel it moved at a quarter of the lyrics window's
rate, which reads as an FPS cap. It now ticks at `int(1000 / eff_hz)` ms
(PreciseTimer), the lyrics window's rate under its FPS cap and power
saving, retuned each tick. A whole-ms interval just under the period is
deliberate: Qt holds a widget's updates to the compositor's frame callbacks
(headless KWin: 240 ticks a second still painted 60 at 60 Hz), so ticking a
little fast lets the callbacks pick the paints. A float-deadline timer at
exactly the panel's rate drifted across them (gap p95 33 ms at 60 Hz, against
17 ms).

Stroke steps run every settled tick. Spacing them 60 ms apart was tried and
made it worse (gaps over 20 ms: 16 → 52 per 10 s at 240): each lone step
missed its own frame, where back-to-back ones share them. A step is up to
~22 ms (a long line's widest halo); at 240 Hz that is a few missed refreshes
just after a line change settles.

Not verified on a real 240 Hz panel: the headless KWin is 60 Hz only.

Its real lag on their machine was the clock, not the strip: streamed songs
froze the lyric time between readings (local_player.md, 2026-11-21). Found
with a temporary rate probe in follow.log (paints/s and how the drawn time
moved); paints were 240/s throughout, the drawn time stood still in 460 of
480 frames in the tray. Confirmed fixed on their screen; probe removed.
