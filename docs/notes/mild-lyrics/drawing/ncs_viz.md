
## 2026-12-08: the picture finished in the process (paint4)

py-spy over ten quick skips: the ncs-viz thread held the window's GIL ~11% of the burst, in
lyrics_gui._ncs_image (QPainter on a QImage: the glow spread up, the dots over it, the colour
through the alpha; PyQt keeps the GIL through it). Now, when the Worker has `wrap`, the job says
`argb` and the process finishes the picture itself -- `paint4`: the 4x glow spread with its four
fixed weight pairs in uint16 (no gathers), then one lookup in a 256x256 table of finished pixels
per colour -- into the shared memory (SIDE_MAX^2 x 4); the thread copies the bytes and
`_ncs_wrap` makes the QImage over them. The side is drawn a multiple of 4 (at most 3 px less,
drawn to size anyway); under 32, and in the thread fallback, the old paths. Every channel within
2 of the Qt picture (640/517/250/20 px, three colours; side by side indistinguishable).

Measured (battery, 640 px, twice each): old 77-81 pictures/s with 0.9 ms of Qt on the window's
side each; new 55-57 pictures/s with ~0 there -- the process now draws and paints on one core.

Then: numpy's composition cost the process 5-7 ms a picture where Qt's costs ~1 -- more work in
all, only moved (per picture at 45/s: window side 3.9-5.8 -> 1.2-1.4 ms, process 15 -> 20-22,
both +13%). So the process paints with Qt itself (`qt_paint`, QtGui loaded there on first use:
+6.3 MB, import 27 ms; QImage over the shared memory, so nothing to copy out there), paint4
kept for when QtGui will not load. Two picture slots in the shared memory (job["slot"]): the next
job is sent to draw into one before the thread copies the last out of the other, so the process
does not wait on the copy. Pixel-identical to _ncs_image (max diff 0 at 640/517/250/20 px).

Final, battery, 640 px: per picture at 45/s, window side 4.3-5.5 -> 0.9-1.1 ms, process
14.0-15.1 -> 16.9-18.4 ms, both 19.4 -> 17.8-19.5 (about the same); flat out, old 79-87 vs new
70-78 pictures/s (one outlier of 35 under load). In the process, per stage: frame() 12.5 ms
median, qt_paint 2.0, paint4 5.6. Not split into two threads in the process: that would win the
rate back but not lower anything's CPU use, which was the condition for it.

## 2026-12-24: arrays kept for two sizes, no waiting by the second

`NCS._sized` keeps the spreading matrix, the dots' places and the splat buffers for the last two sizes, the
wall's and the cover's. The first two were kept for every size seen, up to ~55 MB in the drawing process
over a long resize (worked out from the array sizes, not measured), and the third for one only, so it was made again twice a frame with both on. 80
frames over ten sizes come out the same, byte for byte.

The worker's thread woke once a second for as long as the app ran. It now waits to be asked, with a time
limit only while there is a process to end.

**A process that cannot start.** `_start` kept the process before starting it, so a refused start was joined, which
raises on one that never ran: the worker thread ended, NCS stayed blank and its shared memory was left behind. It is
kept once it runs; without one the thread draws, as was meant. Test: test_viz.py.
