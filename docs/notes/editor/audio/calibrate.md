# `editor/audio/calibrate.py`

## Why — 2026-12-09

The Extra output delay (docs/notes/mild-lyrics/sound/out_delay.md) is a number nobody
knows offhand. Rhythm games ask for it by tapping along to a beat, which works
because tapping WITH a beat, not reacting to it, leaves little reaction time in
the taps.

## How

- A click track, written once to the temp folder (`ttml-editor-click-1.wav`,
  48 kHz mono, 122 s): a 40 ms tone burst every 0.75 s (80 a minute) from
  1.0 s, its first sample on the beat, every fourth higher.
- Played by its own `LocalPlayer` with `hand = False`, on the editor player's
  device and at its volume; the editor's player is paused first. Auto and
  the stretcher still apply, so the result is what is left over for this
  output, measured through the same clock as tapping.
- A tap (Space on the pad, with `keytime`'s wait taken off, or a click) is
  read as how far it falls after its click, in [−150, 600) ms. Four taps to
  settle, then sixteen counted. The estimate is read round the beat (circular
  mean to centre the window, so taps near its edge are not split), then the
  median, leaving out taps more than 100 ms from it; the spread is
  1.4826 × MAD. Too few agreeing: the take starts again.
- Nothing on screen moves in time with the clicks while tapping. After, a
  dot flashes where the number in the box puts each click, to check by eye
  and nudge. Check only does that with the number already set.
- The result takes in the person's own tap timing (people lead a metronome
  by a few tens of ms), which is what tapping lyrics needs, and is Tap lag's
  job too. So after a tapped take, with Tap lag not 0, "Also set Tap lag to
  0" is offered, ticked. `run()` returns (ms, zero_tap_lag); the settings
  window keeps both as its own: the classic dialogue fills its Tap lag box
  (kept on Ok, gone on Cancel), the drawer moves its slider and keeps it
  (`Drawer._set_now`). Check only offers nothing: no taps were read.

## Tap lag — 2026-12-09

Not a duplicate, though the two add on taps: the output delay moves the
whole clock (playhead, preview, replays), local files only, per output; Tap
lag moves taps and gesture times only, any source, one value. Once an output
is calibrated it is 0 for local files, so its note now says it is for
Spotify, where the output delay does not apply. Notes kept short on request:
they set the row heights in the drawer.

## Checked

Offscreen, all audio muted: synthetic takes at 0–590 ms delay land within
20 ms; two wild taps in sixteen are left out; random taps give no answer.
The real (muted) click track plays, and scripted taps through the window
give the delay. Not yet tried by ear.
