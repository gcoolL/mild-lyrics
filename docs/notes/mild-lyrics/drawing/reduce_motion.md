# reduce_motion.py

## 2026-12-22: one switch for less motion

Settings ▸ Look ▸ Motion ▸ Reduce motion: auto, on, off. Auto follows Plasma's animation speed at Instant, GNOME's `enable-animations`, Windows' Animation effects and macOS' Reduce motion; it is read again every 15 s, on a thread.

While on (`view.calm`): word pop, rise, line drop and the beat response are 0; amll's lines keep one size and move together, and so do Braccato's; the background and animated covers stand still; video cuts fade instead of flash or zoom. Lines still scroll, the fill still runs. The rows keep what they were set to: painters ask `value(view, name)`, never the row.

Not touched: the visualiser and music videos (each has its own switch), glow, blur.

Tests: test_reduce_motion.py (every renderer).
