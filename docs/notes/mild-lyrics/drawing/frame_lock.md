# `mild-lyrics/drawing/frame_lock.py`

## 2026-12-26: frames begun ahead of the callback (`Lock`, "Draw ahead" in the editor)

The editor began a frame at the compositor's callback and handed it over when it was painted, 1 to 4 ms later. At
240 Hz a refresh is 4.17 ms and the compositor stops taking frames about 2 ms after its callback in a window, so 17 to
27% of the frames were shown a refresh late, on and off with the machine's load: a small shake left and right.

The player's Draw ahead waits in the swap. The editor's swap does not wait (interval 0, for taps), so here a timer
begins the frame, early enough that it is handed over in the middle of what the compositor takes for one refresh. No
frame is shown later than before, and a key never waits for a swap.

Three things are learnt, from the callbacks alone:

- **When callbacks come** (`hear`, `_look`, `found`). One read while the program paints is read late, and Qt answers some
  asks at once, so single readings are worth nothing; correcting by each one was off by up to 1.8 ms. The true ones
  come together within 0.12 ms. Found so, the grid stays within 0.1 ms of the compositor's own times. A frame that spans the
  callback leaves none to be read in time, so the grid holds for 3 s, or 12 once the difference between the
  screen's clock and ours is known; then a tenth of a second of callback paced frames finds it again.
- **What a frame takes** (`spent`): leaning to the dear ones for when to begin, the plain average for whether it fits at all.
- **When the compositor takes a frame** (`_judge`). It is not the same anywhere: about 2 ms after the callback in a window
  on the 240 Hz screen, about 5 fullscreen, at the callback itself in a private KWin. Twelve guesses each follow what
  Qt would do (one callback asked for at a time; one that comes in mid-paint answers the next ask), and the one that
  foretells the callbacks best is right. The moment moves only as far as to be clear of the guesses that failed:
  moved to their middle without need, it drifted off a good one. Without the first two rules of Qt's the guesses
  explained 15 to 40% of the callbacks, with them 75 to 95%.

It starts at 0.3 ms after the callback in a window and 1 ms before it fullscreen, from what was measured on the 240 Hz screen in
October, and learns from there, each apart.

| made-up compositor, 239.65 Hz, frames up for one refresh | callback | lock |
|---|---|---|
| takes them 2 ms after the callback, paint 1.3 / 2.2 / 3.0 ms | 94 / 47 / 15% | 98 / 98 / 93% |
| any time in 2 ms (0.3 to 2.3 ms needed) | 97 / 74 / 41% | 98 / 94 / 82% |
| at the callback | 100 / 98 / 83% | 100 / 98 / 84% |

| the editor in a private KWin at 240 Hz (it takes them at the callback), frames on their turn | callback | lock |
|---|---|---|
| as it is | 99% | 100% |
| 1 ms dearer | 91-94% | 99-100% |
| 1.6 ms dearer, 3.2 in all | 74-78% | 98% |
| 1 ms dearer, eight programs at 40% of a core, window / fullscreen | 90 / 91% | 98 / 97% |
| 1.3 ms dearer, the same load, window | 78% | 97-98% |

**It checks itself.** All this holds for a compositor that calls back at even times and takes frames at a fixed one. While it
leads, it keeps count of how many callbacks its best guess foretold; under 35% it leaves the frames to the callback for 5 s,
then 10, 20 and so on. A private KWin at 144 Hz, which runs 0.13% off the refresh it says, is such a one; adaptive sync should
be. Callbacks up to 0.8 ms uneven are no trouble (45 -> 95%).

Not used, and as before there: under 100 Hz (at 60 a paint begun at the callback is in time anyway, and the
callbacks of a compositor with time to spare are not even: 100% became 69-93%); under a cap (a frame's callback then comes when the compositor gets to it, not on the grid:
71% against `Aim`'s 91% at 120), off Wayland, while nothing was painted, and when no callback came for 0.1 s, as in a hidden
window. A paint of about a refresh or more is given every second one, evenly.

`strip-frames` in follow.log says how it does: `ahead` (the share of frames it began), `handed_ms` (the moment, after the
callback), `cost_ms`, `shown` (refreshes from one frame shown to the next, by the best guess: all 1 is perfect; also
with the setting off, to compare) and `fits` (how much of the callbacks that guess explains; under 0.5 `shown` means little).

**On a real 240 Hz screen it does not hold** (DP, KWin 6.8.4, NVIDIA, windowed, 2026-12-26). Seven seconds taken moment by
moment: the refresh is what it says (239.63 Hz), but the callbacks go in a rhythm of four, each 0.3 to 0.5 ms later than the
last and then back by about 1 ms, and that whole pattern shifts by a millisecond or two over the seconds. KWin starts to
compose at the coming vblank less what it expects to need (its smoothed render time, twice the variance, a margin), counted
from when it is asked, and calls back after it: not a grid. So the guesses foretold 3 to 25%, and the frames begun by them
were handed over within a millisecond of the moment they are collected, the worst place there is. Begun at the callback
instead, every refresh had its frame (120 of 120 in each half second) while nothing else was going on.

So it leads only once it has been right: 70% (`PROOF`) of the callbacks foretold, over `PROVEN` of them, while the frames were
begun at the callback. The private KWin passes that in about a second; that screen does not, and is left to the callback.

What is left there: stretches of some seconds in which 20 to 25% of the frames come a refresh late, also begun at the
callback, then none for as long. One such stretch recorded (28% late): the gaps between frames shown go 6.1, 3.3, 7.3 ms, one
refresh in four skipped, whenever the frame was handed over (1 to 3 ms after its callback, a third late either way). The skips
kept in step with 60.000 Hz for all 6 s, and drifted half a round against every fourth refresh of this screen (59.91 Hz):
the clock of the second monitor. So it is KWin drawing that one, with something moving on it, and nothing of ours: this
program's other window was on the 240 Hz screen. The rhythm of four in the calm stretches is likely the same thing. Nothing
here can begin a frame around that. In the session it came from, 6% of 57,000 frames were late. follow.log gets a
`strip-raw` row after a stretch with more than one in ten late, three a session, to see whether the others are the same: the last 5000 moments (`callback`,
`callback-late`: read after a paint; `ask`, `begun`, `led`, `handed`), in ms. To go once that is understood.

Tests: test_frame_lock.py (the made-up compositor, then FrameClock), test_editor_frames.py.
