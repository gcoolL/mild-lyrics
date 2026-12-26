# `mild-lyrics/online/remote.py`

## 2026-11-15 — the phone remote

Home ▸ Playing ▸ Phone remote shows a QR code and a link. The page it opens
(`/r` on the Worker) shows the song, its cover, the line being sung and the
next one, and has Previous, Play/Pause, Next, a seek bar and a volume slider.
It works for whichever player is followed, since the commands go in through
`LyricsView.plugin_control`, the same way a plugin's do.

The Worker side is in `server/worker/worker.js`. Against a Worker
without it, the row says the server does not have the remote yet: the desktop
asks the room first (`ctl: true` in its "you" message, `Link.ctl`) and stops
when it is missing.

How it is put together:

  * The desktop makes a fresh 32-byte code each time it is switched on and
    joins a `Listen` room as its host (`listen_along.Link`, `room_of`).
    Nothing is saved; Switch off, or closing Mild Lyrics, ends it and tells
    the phone.
  * The link is `…/r#<code>`. The code is after `#`, so the Worker serving
    the page never sees it, and the room's name is derived from it one way.
  * State and commands are sealed with the code, as listen along's are. The
    page has its own BLAKE2b and sealing in JavaScript; it was checked
    against Python's both ways (55 hashes, 7 sealed messages).
  * A phone joins `as=ctl`: it hears the state as a listener does, and may
    send up to 90 commands a minute (`CTL_FLOOD`), each at most 400 bytes;
    more closes that phone with the flood code. The desktop is not closed.
  * A command is `{v, c, x?, at, n}`. The desktop acts on it only when it
    unseals, is stamped within 20 s of the room's clock, and its nonce was
    not seen before (`SEEN`), so a recorded command cannot be played back.
    Only toggle, next, prev, seek and vol exist; a seek is held inside the
    song.
  * A state is sent when something changed (song, play/pause, line, volume,
    a seek), at most one a second, and every 25 s otherwise. With no phone
    connected nothing is sent after the first.

Whoever has the code can control playback and read the current line until it
is switched off. The dialog says so.

The QR code needs the optional `segno` package (a setup item, "Phone remote's
QR code"). Without it the dialog shows no code and Copy link still works.

The cover is loaded by the phone from the cover's own address (https only,
no referrer), so that image host sees the phone's request.

Tested against a local `wrangler dev`: the real page's script run in node
with a stand-in DOM showed the song, line, cover, position and volume, and
its five controls arrived in order with the right values; replayed, stale,
forged and unknown commands did nothing; 120 presses at once closed that
phone after 90 while the desktop stayed; switching off reached the phone.
The row and the code dialog's path were driven in the offscreen window, and a
segno code was decoded back with zbarimg. Not tried on a real phone browser.

## 2026-11-19 — the remote as a player

The page is now laid out like a phone's music app: the cover large over a slow
wash of its own colours (shrinking when paused), title and artist, a scrubber
with elapsed and remaining time, the three transport keys, volume, and two tabs
underneath for **Lyrics** and **Playing Next**. Both tabs shrink the cover into
a small head row.

Lyrics are drawn the way the column draws them: every syllable fills left to
right on its own timing, a word lifts slightly as it is sung, a held note
(≥ 1 s) glows and swells, duet lines sit on the right, background vocals are
smaller, interludes are three dots that fill. Lines move up in a staggered wave
and blur with distance. Dragging the lyrics stops following for 4 s (or until
"Back to the line"); tapping a line seeks to it. Line-timed lyrics are split
into words timed by their letters, as `render_pieces` does; untimed lyrics are
a plain scrolling list. The screen is kept on while the Lyrics tab plays.

Playing Next lists up to 30 songs. Tapping one plays it: in Mild Lyrics' own
queue that is `LocalPlayer.jump` (the same step Home's queue click now uses),
in Spotify's it is `request_skip`, as the browse queue does; a plugin player's
queue is listed but not playable. A jump carries the queue's key and is only
acted on when that key is still the current queue, and the row still holds the
same track object (compared with `is`).

How it travels:

  * Two more message kinds beside the state: the song's lyrics (`lyr`) and its
    queue (`que`). Each is deflated JSON behind a `Z` and a 3-byte length,
    padded with zeros so that sealed it is over `STATE_MAX`. The Worker keeps
    only messages up to `STATE_MAX` for whoever joins next; larger ones, up to
    `EXTRA_MAX` (48 KB), are passed on once and not kept. That is the whole
    Worker change.
  * The state carries `lk` and `qk`, the keys of the lyrics and queue last
    built, plus `k` (the song) and `off` (`track_offset`). Once timed lyrics
    have been sent, the state leaves out `line`/`next`, since the phone sings
    from the lyrics themselves, so a state now goes only on song, play/pause,
    seek or volume changes.
  * Lyrics are rebuilt only when the column's `lines` list (held, compared with
    `is`), the song, the lyric state, romanisation or `synced` change. They go
    out when a phone is connected and the key differs from what phones were
    last sent. A phone joining resets that, and so does a `hi` command, which
    the page sends if its keys still disagree with the state after 3 s
    (honoured at most every 5 s).
  * The room closes a sharer past 60 messages a minute. Every send is
    counted: states stop at 50, lyrics and queue at 40, so a state always has
    room. Twenty Next presses in 5 s peaked at 34 a minute, and the phone ended
    on the right song with the right lyrics and queue.
  * The phone needs `DecompressionStream` (Safari 16.4+, Chrome 80+) for the
    lyrics and queue; without it the page says so and keeps the transport.

Sizes measured over a third of the Spicy cache (1238 songs): sealed lyrics
median 1.5 KB, p95 5.2 KB, largest 11.6 KB. The page's pure-JS unseal of that
largest one takes 24 ms on this desktop. If a song ever exceeds 48 KB, it is
sent with whole lines in place of syllables, and failing that as "none".

Tested end to end against `wrangler dev` with the real `Remote` and a fake
window, in headless Chromium at 390×844 and 360×640 over CDP, with covers
served from local files: now playing, lyrics (fill, duet, background,
interlude, drag, tap-to-seek), queue (jump, a song with no cover), pause, the
skip storm. The listen along tests still pass against the changed Worker. Not
yet tried on a real phone.

Deployed 2026-11-19 (version e65ab82d) with `npx wrangler deploy` from the
Worker folder, after a `--dry-run` showed the same bindings and no new
migration. Before it, the live `/r` was already the first remote page, so the
deploy added only this change. Against the live Worker, the fake window and
headless phone got the lyrics, the queue, a seek and a queue jump through.

## 2026-11-19 — the page was slow on a mid-range phone

Very laggy on a OnePlus Nord CE3 Lite. Measured in headless Chromium at
390×844 with the CPU slowed 4–6× (software rendering), counting frames over 4 s
per view:

  * **The cover wash was nearly all of it**: two canvases far larger than the
    screen with a CSS `blur(48px) saturate(1.7)`, turning. That blur is redone
    every frame: 16 fps in every view; 30 with the turning stopped; 60 with the
    wash gone. It is now blurred once when the cover arrives (12 px → 48 px
    canvas with a canvas `filter`), and the browser's smooth scaling of that
    tiny canvas does the rest, so each frame only scales and turns a small
    texture: 60 fps. The drifting layer is cut to a soft round blob in the same
    step, since without the CSS blur its square edges showed.
  * **A long song** (99 lines) dipped to ~54 fps with 80–100 ms frames in the
    lyrics view: each line change rewrote all 99 lines' positions, and every
    line held a GPU layer and a blur. Now the column moves as one (one
    write), only the lines from 3 above to 10 below the sung one are moved back
    by the same step and released one after another (the wave, as before) and
    blurred; far lines hold no layer. Per-line on/done flags are cached so the
    frame loop writes nothing for lines that did not change. 60 fps, no long
    frames, at 6×.

Headless software rendering is not that phone's GPU, but the cost that was
there showed plainly. Deployed as version c50f9589.

## 2026-11-19 — sung late, and plain beside amll

The phone's lyrics ran behind the window and its fill looked plain, with long
words seeming to wait before they lit. Three causes:

  * **The clock.** Both sides set "server minus ours" from the room's greeting,
    stamped when the socket opened and read one trip later, so each was late by
    its own one-way trip; the phone, on mobile data, by more than the desktop.
    A state's `at` then meant different instants on the two, and the phone sang
    late by the difference: 43 ms with both on this machine, more over a phone
    network. The room now answers a text `"t"` with `{"t":"now","now":…}`
    (said as `clock: true` in the greeting; host and remote only, a listener's
    text still closes it), stamped as the ask arrives. Each side takes the
    offset from the shortest of its last eight round trips: the phone times 5
    on connecting and one a minute, the window 4 on connecting and one every
    2 minutes (`Link.time_room`, counted in the remote's message budget).
    Measured after: the phone's song clock within 4 ms of the window's, and
    within 3 ms with 150 ms of emulated latency on the phone.
  * **The fill edge.** The gradient ran over 30 % of each syllable's width,
    with the solid part trailing the true position; on a long word that band
    is wide, so the word looked to start late. It is now Mild Lyrics'
    `sung_grad`: the edge at the exact sung fraction of the measured width,
    softened by a quarter of the type's height either side.
  * **The look.** Following the amll renderer: each syllable floats
    up 0.07 em as it is sung and stays up; a held word (1 s or more, 2–12
    letters) swells letter by letter (each letter's rise and grow over 3/(n+2)
    of the word, staggered) under the word's glow, each letter filled from the
    word's edge. Lines wrap balanced (`text-wrap: balance`), as the window
    balances its rows, instead of leaving one word on a last row.

60 fps with no long frames at 6× CPU on a real cached song. Deployed as
version 44a2da9e; against it the window's own clock moved from 36 ms off
(the greeting) to about 1 ms, on 24 ms round trips.

## 2026-11-19 — amll's own held words, the window's face, ad-libs

  * **Held words** follow `Amll.emph_of` itself rather than a sketch of it: the
    word gate (Pop only past, else 1 s, times max(0.8, (letters/4.5)^0.6)), a
    letter setting off when the fill reaches it, AMLL's amount, grow, glow
    (`EMP_GLOW` share, `glow_of` radius), sin² bob with leans, the tail and Pop
    linger, the line's last word 1.6× / 1.2× longer, and the word spaced for
    one `room` scale outward from its middle (emph_plan's loop), into at most
    half the gap to each neighbour and none past its row's start. Every word
    floats on `word_lifts`' schedule (ease-out over its length, at least
    0.3 s, never above the word before it), as a word rather than per
    syllable. The fill edge's softness is `sung_grad`'s, 0.22 of the type's
    height.
  * **Settings travel.** The state carries `fx` (pop, rise, Pop linger, Pop
    only past, glow, Glow long words) and `font` (family, weight; the column's
    Black, 900, unless pinned). The page asks Google Fonts for the family (a
    variable range, then fixed weights, then plain), as the window's
    `fetch_font` does, and keeps the phone's own face if Google has none. A
    change of `fx` rebuilds the lyrics, since the gate decides which words are
    split into letters.
  * **Ad-libs** were blurred as lines of their own: one row below the sung line
    meant one step of blur. Blur now counts main lines; an ad-lib takes its
    line's distance, and any line being sung is sharp.
  * `/r` is cached for 5 minutes, not an hour, so a fix reaches a phone that
    reloads.

60 fps at 6× CPU on a song with 11 ad-libs and 44 lines with held words.
Deployed as version f567afac.

## 2026-11-19 — taps on lines, and the credits

  * **Tapping a line did nothing on a phone.** The lyrics view's message layer
    ("Finding the lyrics…", empty once they are in) lies over the whole view
    and took every touch; the harness had clicked lines from script, which
    never asks what is under the finger. It now passes touches through
    (`pointer-events: none`). Checked with real touch events over CDP: the tap
    seeks the window to the line.
  * **Credits.** The window's credit block (its writers, source and "made by"
    rows, `credit_rows`) goes in the lyrics document as `cr` and sits under the
    last line, as in the column, for timed and plain lyrics alike; the faces'
    gap characters become spaces.

Deployed as version c6363451.

## 2026-11-19 — sticky buttons, stale play state, flick scrolling

  * **The press bubble stayed on** after two quick taps: it was `:active`, which
    Android can leave set when a second tap is held as a possible double-tap
    zoom. The bubble is now a class set on pointerdown and taken off on
    up/cancel/leave (600 ms at most), and the keys are
    `touch-action: manipulation`.
  * **Play/pause from the PC not always shown.** Pauses and resumes in the
    window reached the phone within 50 ms in the harness, also across quick
    runs of them; what could hold a wrong state is the socket. A phone asleep
    can lose it without a close event, and the page then shows the last state
    for good. The page now times what it hears: nothing for 40 s (the window
    says something every 25 s) is a new socket, and on coming back on screen
    it asks the room's time and, with a new `st` command, the window's state
    (the state only; `hi` also resends lyrics and queue), dialling again if
    nothing answers in 3 s. A play/pause pressed on the phone is shown at once
    as a guess and asked about with `st` if no state follows within 1.5 s.
  * **Scrolling stopped dead** when the finger lifted. A flick now carries on
    at the finger's speed over its last 100 ms, losing 0.2 % a millisecond,
    held between the first and last lines; a touch catches it without seeking
    to the line under it. The 4 s return to the sung line counts from the end
    of the glide. Measured: a 200 px flick glides another ~350 px over ~2 s.

Deployed as version 2137eeaa.

## 2026-11-19 — vanishing held words, clipped letters, jitter

  * **A held word vanished**, mostly a line's last one. The letters' places
    were read as `offsetLeft` differences, a letter's against its syllable's;
    a letter wrapper is positioned (for its glow) and the moving word has
    `will-change`, so the two offsets could be from different ancestors, and
    the spread (emph_plan's loop plus the neighbour limit) pushed the word
    ~180 px off. Places are now summed up to `#lyr` (`xIn`/`yIn`). The line's
    last word showed it most because its bigger room (1.6× amount) always
    spread.
  * **The glow** is no longer a `drop-shadow` on the letter whose fill is
    `background-clip: text` (Chrome can paint such an element as nothing): each
    held letter is a wrapper (moved), a blurred white copy behind (only its
    opacity changes, at `Amll.HALO_SCALE` 0.4 of the light) and the filled
    text.
  * **Clipped letters** (tall capitals, descenders): the fill is a background
    on a box one line tall (line-height 1.16, Outfit's glyphs ~1.26 em), so
    whatever stuck out had no colour. Syllables and letters get 0.2 em above
    and below, given back by margins. Not at the sides: overlapping boxes took
    the lyrics from 60 to 27–38 fps at 6× CPU; vertical only stays at 60.
  * **Jitter**: the moving word and letter wrappers of the sung line are
    `will-change: transform`, so a fraction-of-a-pixel lift moves a layer
    instead of re-setting the text on the pixel grid; and a new state (or a
    better clock) under 0.6 s off from where the phone was is eased in over
    0.4 s rather than jumped to.

60 fps at 6× CPU at three places of a 99-line song. Deployed as version
17076451.

## 2026-11-19 — letters cut at the sides, the glow

  * **Cut at the sides**: overhangs past a syllable's advance had no fill,
    worst where syllables of one word meet. A plain word is now filled as one
    piece (`.wf`, the edge at the end of its run of reached syllables, as
    `sung_edge`), with 0.12 em of room each side. Room given back by negative
    side margins cost half the frame rate at 6× CPU (any amount, even
    0.04 em; the room alone did not), so it is given back otherwise: spaces
    are 0.24 em narrower (`word-spacing`), a row starts 0.12 em further left
    (a duet line's ends 0.12 em further right), a held word's box has the same
    room, and a held letter has 0.06 em each side with `letter-spacing:
    -0.12em` and is drawn 0.06 em back by `left` (no layout). Its glow copy is
    placed to match. Measured against top-and-bottom room only, under another
    job's load: 51 against 56 fps averaged at the hardest place.
  * **Glow**: held letters' light at 1.25× the letter's glow (was
    `HALO_SCALE` 0.4×, which read as too faint on a phone), blurred at 1.5×
    `glow_of`'s radius.

Deployed as version 1855e6b1.

## 2026-11-19 — grown letters cut, credits out of reach

  * **A held letter cut off as it grew.** Its side room had been given back by
    `letter-spacing: -0.12em`, which narrows the box but not the glyph: the
    glyph's right side lay outside the box and had no fill, plain once the
    letter scaled. Held letters now have 0.12 em each side given back by
    negative margins: only the sung line's held letters have them, and the
    frame-rate cost measured on whole words did not show here (47–57 against
    54–56 fps, too noisy to tell apart under another job's load). The fill
    edge adds the padding back.
  * **The credits could not be scrolled to**: the drag and flick limits ended
    at the last line's top. They now reach the middle of the credit block.

Deployed as version b153c16f.

## 2026-11-19 — credit links, a stale "Finding the lyrics…"

  * **Credit links.** The lyrics document carries `crl` beside `cr`: each
    row's links as the window's `credit_links` / `credit_rows` have them
    (Spicy's contributors, Unison, Genius: links a source's terms may require),
    https only. The page links the words that name them, opening in a new tab;
    the end of a drag over one does not follow it.
  * **"Finding the lyrics…" stayed** when the lyrics came before the state
    naming them: the message was only looked at again while the two disagreed,
    so the state that made them agree never cleared it. Every state now looks.

Deployed as version 7f57164f. The window must be restarted for `crl`.

## 2026-11-19 — layers for the lines near the sung one

The lines in `near` (3 above to 10 below the sung one: those the wave moves and
the blur touches) are `will-change: transform, filter`; far lines hold no
layer, as before (a layer on each of 99 lines had cost frames). Without it the
browser promotes a line when its wave transition starts and drops it after,
re-rastering it both times. Not measurable here: under another job's load the
same build read 42–60 fps at 6× CPU from run to run, and headless rasters in
software. Deployed as version 5a6a3863.

## 2026-11-19 — cut at the left edge

What was still cut on the left was the lyrics view's own clip: `#lyrv` is
`overflow: hidden` and sat exactly on the column, which starts at the page's
26 px gutter, so a glyph reaching left of its advance (J, j, y), a blurred
line's soft edge or a glow at a row's start lost what lay past it. The right
side has the lines' 8 % padding in hand. The view now reaches the screen's
edges (`left/right: -26px`) with the column kept by 26 px of padding; `#flat`
and the "Back to the line" pill keep their places. Same text position (26 to
386 px at 412 wide), no sideways scroll, taps still seek. Deployed as version
a2da7e58.

## 2026-11-22 — long words stepping in Firefox

Words still looked jittery going up, in Firefox on the phone and on a PC, as
if caught between frames. Firefox's WebRender puts text under a flat
translation on whole device pixels: a word's 2 px lift moved in a couple of
one-pixel hops, plainest on long words, whose lift is slowest. Measured in
headless Firefox (BiDi screenshots, ink centroid with the word set 0 to 1 px in
tenths): `translateY`, a scale beside it, Web Animations and CSS transitions
all stayed put to 0.5 px and then hopped 1 px; `perspective(1000px)
translate3d(0, y, .01px)` moved in tenths, as sharp at rest (1/255 off), and
held letters inside it moved in tenths too, where on their own they hop. The
sung line's words, the near lines' wave and the lyrics box now move by that
transform. 60 fps at 6× CPU either way.

The page's clock inside a frame is now rAF's stamp on the wall clock
(`frameAt`, the Date.now/performance.now gap smoothed), not `Date.now()` when
the callback ran, so a late callback no longer moves a slow lift unevenly.
`bench/remote/jit.sh <seek>` prints per-frame reversals/stalls of the sung
line's words; Firefox scripts in bench/remote/ff.

## 2026-11-22 — a brighter held-word glow, credits in the wave, Firefox cost

  * **Glow.** It was all but invisible: one word-level opacity at the
    letters' mean, while each letter glows only as the fill passes it, so the
    mean peaked at 0.15 on a 1.7 s word (0.07 on "yeah"). It now takes the
    brightest letter's light, which then flickered on long words (the
    brightest letter of the moment dips between one letter's peak and the
    next), so it is now one envelope per word: up with the first letter's
    light, held at the word's `lit`, down with the last letter's; one rise and
    one fall per word, measured per frame. At 0.75× (1.25× and 0.9× read as
    too much): peaks 0.225 on "sometimes", 0.13 on "yeah". The copy also lay
    *over* its letter (absolute, so painted after the in-flow ink) and blurred
    the letter itself; it is now behind it (`z-index: -1` in a `.ch` stacking
    context). A 2.5× light with a stroked copy was tried and was far too much:
    the glow should add to the letter, not become it.
  * **Credits** jumped with the column on a line change while the lines
    eased; they now take the wave as one more line after the last (moved back,
    let go with the next stagger). Measured: at most 9 px a frame, where they
    had jumped a line's height.
  * **Firefox's cost.** Headless Firefox on CPU seconds over 9 s of playing
    (`bench/remote/ff/ffps.sh`, the cgroup's cpu.stat; fps at a CPU quota was
    too noisy to rank): about 6.0 s; no line transitions 5.0, no blur 5.7, no
    blur transition 5.6, no glow 5.9. The 3D lift costs a few per cent on every
    word, so only a word while it rises or bobs (`.mv`) has it (5.86 against
    5.68 flat, inside the noise); the lines and the column move flat again
    (large moves, where a whole pixel does not show). Headless Firefox rasters
    in software, so the phone's GPU cost at line changes (the wave and ~13
    blurs changing at once) is not measured here.

## 2026-11-22 — unspaced Japanese

A Japanese line without spaces was one word to the page (words end only where
the joined flag does), so every line passed the held-word gate and, being one
`nowrap` box, ran off the side instead of wrapping. The window now cuts each
run of joined syllables as the column does (`Amll.cjk_words`: Japanese where
pykakasi starts a word, other CJK a syllable at a time) and sends the cut as
joined = 2, a new word with no space before it; the page joins such words with
a zero-width space (a place to wrap, no width) and drops the side room on that
side (`.zl`/`.zr`), since no space gives it back. Line-timed CJK is cut a
character at a time on the page. The held-word gate counts letters as the
column reads them (`_letters_of`: kana two, small kana one, kanji three). On a
cached 45-line Japanese song: no line overflowing, widest word 0.88 of the
line, 34 held words.

The window of 11-22 had not been restarted, so the phone still got whole
lines as words. The page now makes the same cut itself when the lyrics
document lacks `cj` (a window from before): Amll.cjk_words' rule, with
`Intl.Segmenter("ja")` word starts standing in for pykakasi. A window that has
cut says so with `cj: 1` and its cut is kept as it is (the segmenter cuts some
words pykakasi keeps, 8時|過ぎの). Both ways on the cached song: nothing
overflowing, widest word 0.88 of the line; an old window without the page
cut reproduced the report (9 lines overflowing, every line held).
`bench/remote/host_oldwin.py` plays the old window.

## 2026-12-14: community (Spicy Lyrics) lyrics on the phone again

The page showed an empty lyrics view, with no message, for any song whose sync
came from Spicy Lyrics. `lyrics_doc` reads its state from `plugin_lyrics()`,
which since 12-10 answers `state: "kept"` (no doc) for a Spicy sync so plugins
never get one -- and `lyrics_doc` passed anything but `"ready"` on as the
state, which the page has no message for. The relay-only change of 12-14 made
Spicy the source for more songs, so it showed more.

`lyrics_doc` now takes `"kept"` as `"ready"`: the rows come from `self.v.lines`
as before, not from the plugin's doc. The page is Mild Lyrics' own and sealed
end to end to the user's phone, as Mild Connect already sends Spicy syncs to
paired devices (connect.py, `_spicy`). Plugins are still refused. No Worker
change. Backup: remote.py.before-1214kept.

## 2026-12-24 — the font comes through the Worker

The phone asked Google Fonts itself, which gave Google its address. The page now
asks `/f` on the Worker, which fetches the CSS and points the files at `/f/…`.
Bundling was refused: the phone shows whichever font the window has, and that can
be any of Google's. Costs a request for the CSS and one per file used, then the
phone's cache holds them.

## 2026-12-25: a forgotten page dialled once a minute

Seen in the dashboard: one room, a new socket every 60 s for over twenty minutes, from
just after the player was restarted. That fits a page left open in a browser: a restart
makes a new remote with a new room, so the old page's room has nobody in it. The page
took 40 s of silence for a dead socket and dialled again; hidden, its timers run once a
minute, so it was once a minute for as long as the tab was open. On the page's own script
with a clock of its own: 60 dials in an hour hidden, 31 in half an hour on screen. Each
is a request of the free plan's and a line with the phone's address in Cloudflare's
traffic record.

Now a page nobody looks at does not dial, and does not after a drop either; coming back
on screen does, as before. On screen, 30 s of silence asks the room the time, which the
room answers itself, so only a socket that is really dead is replaced. 1 dial in both
cases. `test_remote_page.py`; in Chromium against `wrangler dev`, 58 s alone in a room:
2 sockets before, 1 after.
