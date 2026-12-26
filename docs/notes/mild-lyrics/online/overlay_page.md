# `mild-lyrics/online/overlay_page.py`

## 2026-11-16 — the stream overlay

After Sunamu's OBS widget. Settings ▸ Home page ▸ Streaming ▸ Stream overlay
serves the sung line as a transparent web page on this computer, to add in
OBS as a browser source. Switching it on copies the link; the Overlay link
row shows and copies it again. Off by default, and remembered.

  * `http://127.0.0.1:<port>/overlay`, the first free port of 28974-28979 so
    the link in OBS survives restarts. The server binds loopback only and
    refuses a request whose `Host` is not `127.0.0.1` or `localhost`, so a
    web page elsewhere cannot point a name of its own at it and read along.
    Only `/`, `/overlay` and `/events` exist. The page loads nothing from
    anywhere else.
  * `/events` is server-sent events. A state carries the lead line
    (`desktop_strip.state`: no ad-libs or credits), its syllable marks, the
    next line, and a clock: `pos` read at wall time `at`, with `rate` and
    `playing`. The page runs that clock itself and fills each syllable per
    frame, so a state is sent only when it says something new (`differs`):
    another line, pause, speed, song, a seek (more than `JUMP`, 0.25 s, off
    the clock), or `KEEP_ALIVE` (5 s) of silence.
  * The window's state is read every 100 ms while a page is open and not at
    all while none is (the timer idles at 500 ms to notice one).
  * The page's letters are transparent with the fill as their clipped
    background, so the line is lifted with `filter: drop-shadow`: a
    `text-shadow` shows through the letters and dulled the colours by half.

URL options: `size` (px, 48), `sung` and `dim` (hex without `#`), `align`
(left/center/right), `at=top`, `font`, `next=0` (no second line),
`shadow=0`, and `bg` (a hex colour, to look at it in a browser).

Tests: `tests/test_overlay_page.py` (32: states, the real server on
loopback, the event stream, the refusals). The page was rendered once in
headless Chromium with a stubbed event source: the fill stops mid-syllable
where the clock says and the sung colour is exact. Not tried in OBS.

## 2026-11-17 — the window's look, and settings of its own

Settings ▸ Streaming gains five rows under the switch and link:

  * **Overlay look**: `window` (default) sends the window's look with
    every state: the lyric font family and weight, sung and duet colours,
    the glow colour and amount, alignment, line spacing and text size.
    `plain` is the old white text.
  * **Overlay lines**: the line alone, line + next (as before), 3 lines
    (one before, one after) or 5. The column slides up a line when the
    song moves on, as the window's does. The snapshot carries up to two
    lines before (`before`) and one after the next (`after`).
  * **Overlay place** (bottom / middle / top), **Overlay text size**
    (times the window's own size when the look is the window's), and
    **Overlay song card** (title and artist for 6 s at each new song).

A font the app fetched (Settings ▸ Font, kept in the fonts cache) is not
installed, so OBS cannot find it by name. `/font` serves that one file
(loopback only, like the rest), and the page loads it with `@font-face`.
System fonts are named directly. The link's own parameters still win over
the look (`size`, `sung`, `dim`, `align`, `font`, `shadow`, plus `weight`,
`glow`, `lines`, `card`, `at`).

This is the window's settings, not its renderer: the fill is the page's
gradient sweep, not the renderer's motion. A true mirror would mean
painting a second view and encoding frames.

Tests: test_overlay_page 42. Rendered in headless Chromium with the fetched
Satoshi served through `/font`, left at 3 lines and centred at 5. Not tried
in OBS.

Opened in a plain browser tab, the page was white text on the tab's white
page: the unsung part was invisible and the other lines were only their
shadows. Outside OBS (no `window.obsstudio`) and without `bg=`, the page now
draws a dark preview background and says that OBS sees through it.

## 2026-12-24

- The page's server does not reuse addresses on Windows: SO_REUSEADDR there lets two players hold one port,
  and OBS's link reached either. The second player now takes the next port, as elsewhere.
