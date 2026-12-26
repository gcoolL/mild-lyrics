# Still to do

Reported and not yet fixed. Some of it is blocked on evidence -- a song
nobody has named, a question only the reporter can answer -- and
some is work that is understood and simply has not been done. Each entry
says which, what is already measured, and where to start.

Only what is open is listed. Fixed items are in the commit log, which says
what the measurement was. What was measured and refused, and every entry
taken off this list, is in [closed.md](closed.md), word for word, so nobody
re-derives it.

**Where things are.** The test suite, `bench/`, `sync/`, `eval_blends.py` and
the `tools_*.py` probes are not in this repository any more: they are in
`~/mild-lyrics-archive/` (`tests/`, `bench/`, `sync/`, `aligner/eval_blends.py`,
`tools_*.py`). A `tests/test_x.py` below means
`~/mild-lyrics-archive/tests/test_x.py`. The player's modules, `doctor.py`
included, are in `mild-lyrics/`; there is no `aligner/` in the repository.


## What the Genius credit left open

The credit is done (`genius_roman.credit_of`; see closed.md). Two things it
turned up:

  * whether `lyrics_marked_complete_by`, `lyrics_marked_staff_approved_by`
    and `verified_lyrics_by` are on `/songs/<id>` for songs nobody has
    verified, and how often the line is simply absent. Watch the first real
    fetch against a token.
  * a search hit carries fields nothing reads yet: `apple_music_id`, and a
    `media` list with a Spotify `native_uri`. The Spotify id is a second
    opinion on WHICH RECORDING a Genius page is about, which `_same_cut`
    answers from title text today. Blocked on seeing the fields: on
    2026-10-30 a plain request to `genius.com/api/search/multi` got an HTML
    challenge page, so this waits for a real fetch through the app.


## CPU work left: the Windows and macOS player reads

What is left of the 2026-09-29 list (the rest was done or measured and closed
2026-10-16; see closed.md). Windows SMTC makes three COM calls a reading, and
an `asyncio.run` per call where the projection has no `.get()`. macOS starts a
thread and an `osascript` process every 0.25s per player. Neither can be run
here, and both are Windows-or-Mac-only paths, so they wait for somebody who
can measure them. (MPRIS, the one that could be measured, is one GetAll now.)

**Windows measured 2026-10-25** on the Windows laptop while following Firefox:
the `mild-winrt` thread (named by a py-spy dump) used 2.7% of one core over
30s, about 2.3% across the run. The whole process used 92%, about 80 of it
drawing (the main thread in DrvSwapBuffers, plus two Intel driver threads),
with GPU on and the bloom visualiser. The reads are not worth trimming before
the drawing is. macOS is still unmeasured.

**Noticed and not looked into.** Under the offscreen platform,
resizing the window every frame while grabbing it segfaulted now and then: one
run in eight, on 2026-09-29, with a harness that was not kept. Tried again
2026-10-30 on the real window offscreen, with the network refused and a random
size on every frame for 300 frames, lyrics view then Home, 12 runs (3,600
resize-and-grabs): no crash. The one offscreen segfault seen that day was an
exit race, fixed (lyrics_gui.md, 2026-10-30), and the 09-29 runs may have been
that one too. Open only until it is seen again; then keep the core
(`coredumpctl dump`) and the harness.


## Keyboard layouts other than QWERTY

Windows AZERTY is done (confirmed on the Windows laptop 2026-10-25), and so
are non-Latin layouts (2026-10-30; closed.md has both entries as they stood).
**Left:** macOS reads no layout and keeps the US names. A Cyrillic or Greek
layout there falls back on the US letter at each key (`keymap.US_LETTERS`),
which is right for a US board and off for AZERTY; unverified, no Mac here.


## Windows: one song played with no sound at all

Blocked on evidence. On another person's Windows machine the music video played
and the lyrics ran, so the local player's clock was moving, but nothing was
heard. Clearing "Fetched audio" was followed by working sound. That cache
(`fetched/<tid>.wav`, `local_align._kept`) is only read by alignment: nothing
in `local_player` plays from it. So whatever fixed it was probably something
else that happened at the same time: a fresh resolve, or a restart dropping the
kept link in `stream-urls.json` (`Resolver.live`, kept while `expires` is more
than 10 minutes off).

**Shipped blind 2026-10-30, the likeliest cause.** `QAudioOutput` stays on the
device that was the default when it was made, so a headset, Bluetooth or HDMI
switch leaves the song playing (clock, video and lyrics moving) where nobody
hears it; a restart picks the new default. `LocalPlayer._outputs_changed` now
moves onto the default whenever `QMediaDevices.audioOutputsChanged` fires, and
writes `local-output` to `follow.log`. A loaded song with no audio track writes
`local-silent`. Wanted from that machine, if it happens again: the song, and the
`follow.log` rows around it (`local-output`, `local-silent`, `local-error`, the
resolver's pick) plus `stalls.log`.


## Windows: the window freezes while the mouse moves over it

Probably fixed in 1.2.1; which version the reports came from is not known.
Reported on some Windows machines: moving the pointer over the window freezes
it, keeping the pointer still does not, and it recovers after a while. That is
the shape of the 1.2.0 fault fixed on 2026-10-29 (lyrics_gui.md, "Hover polled
the output device once per mouse move"): every move woke `_watch_device`, and
on Windows each poll is a WinRT call that holds the GIL. 1.2.1 polls at most
every DEVICE_POLL, and STALL_AFTER is 2s, so a hover stall now leaves a stack
in `stalls.log`.

Measured offscreen 2026-10-30 on 1.2.1 (real LyricsView, 1500 synthetic
moves): a move costs ~0.13ms in the lyrics view and on Home, and p99 2-3ms
with a GIL-busy Python thread beside it. Still a suspect on Windows:
`_FrameFilter`, which runs Python, and so takes the GIL, for every Windows
message while `win_material` is on (clear background + mica/acrylic/tabbed).
Trimmed 2026-10-30 to read the message id alone first (0.18us a message
against 0.78us). Wanted: whether it still happens on 1.2.1, and if so
`stalls.log` and the Background and Backdrop settings.


## Windows: fullscreen on a shared screen, unconfirmed in Discord

Fixed 2026-12-26 and measured on the Intel laptop with GDI and Desktop
Duplication reads (gpu_canvas.md, `screen_row`). Not seen in Discord, and not
on NVIDIA or AMD.

  * Wanted, from somebody whose stream stood still: whether it moves after the
    update. If not: the GPU and driver, whether Always on top is on, and
    `follow.log`, where `direct-short` or `screen-row` with `on: true` means
    the row was left.


## Windows: frames on the vertical blank, 240Hz unconfirmed

Built 2026-11-03 for the Windows 1.2.2 report: animations "correcting
themselves", and 160-230fps on a 240Hz panel. `win_vblank.VBlank` times
frames on the display's vertical blank, with DWM's timing (lyrics_gui.md,
"Windows frames on the vertical blank"). Checked on the 60Hz laptop
2026-11-08 (the blank waits and DWM's timing agree). There is no 240Hz
Windows screen to test on, so it ships with the Settings row Motion > Frame
rate > Frame timing (auto/off) as a safety switch.

  * Wanted, from a 240Hz Windows user after the update: whether the stutter
    and the fps drops on line switches are gone (For Me - Throttle was the
    test song). In `follow.log`, `frames vblank-hz` means the window is on
    the blank; `frames vblank-gave-up` gives a `why`. If it stutters, the
    answer is Frame timing: off.
  * Once 240Hz is confirmed, remove the Frame timing row (`vblank`,
    VBLANK_MODES, `--vblank`); it is meant for this one update only.


## Key and takes: what is not known yet

Built 2026-12-22 (`docs/notes/mild-lyrics/sound/key_shift.md`, `take.md`):

  * a take has only been recorded from made-up sound: how well a real
    microphone, and a Bluetooth headset's lag, land on the song is open;
  * the song key has been checked by measurement, not by ear; Windows and
    macOS untried, and there ffmpeg may lack rubberband (the fallback is
    looser in time).


## Sing: what is not known yet

Built 2026-11-15 (`docs/notes/mild-lyrics/sound/sing.md`); in use on Linux and
Windows. Open:

  * macOS untried: QAudioSink from a QThread, the mapped file still open when
    its song finishes, and no GPU path but CUDA;
  * a first-heard stream sings once it has been kept (2 s in, then the
    download); the next song's stream is saved ahead, the first one is not;
  * the first 0.8-1.1 s of a song never split before plays with its vocal;
  * other speeds than 1x and casting play the song whole;
  * crossfade and gapless between sung songs (built 2026-11-28, a second Sing
    player for the incoming song) checked with fake players only, not heard;
  * the home page's own now-playing bar has no Sing control.


## Left open by the 2026-12-24 read-through

Every module was read that day; what was fixed is in each module's note under that date, and what only a
person can try is in [to-test.md](to-test.md). Seen and not done:

To decide

  * `connect/playing.py` `_serve`: the server for songs handed to a paired device runs until Forget, also with
    Connect off (a song playing there would stop).
  * `editor/app/sound.py`: the scrubber decodes the whole song at every load, 5.8 MB a minute. At the first
    scrub instead, that scrub would be silent until it is decoded (heard from then on since 2026-12-26).
  * `viewer/window/offsets.py` `audio_sink` starts `pactl` every 2 s while playing; `pactl subscribe` is one
    process that stays.

Understood, not done

  * `sources/asides.py` `_peel_bracket` and the donor pool in `sources/blends.py`: a whole donor line never
    matches a bracket, because its words are read as if it were a group. The fix lifts more brackets out of
    lines, so the blends have to be measured before and after.
  * `enhancer_pw.py`: when the system-wide sink's process dies by itself (PipeWire restarted), nothing starts
    it again and the page says "starting…" for good.
  * `editor/collab`: the host's own edits are not held to the limits a joiner is (a 201-letter syllable makes
    joiners leave), and a joiner's refused edit gets no answer, so it stays on their screen.
  * `viewer/window/line_building.py` `sounding` and `active_indices` walk every line each tick, about 1 ms at
    5,000 lines. Lines are changed in place (`romaji_fit.py`), so a kept list has to be dropped there.
  * Mild Connect, the other device's volume by the wheel: four notches 1.2 s apart come out as three about one run in
    three (test_connect_volume.py, before 2026-12-24 as well), the device's answer to the notch before arriving late.
  * `file_care.py` `tidy` compares names and reads fingerprints on the window's thread before its dialog.
  * `caches.py`: the packed kanwa table (16 MB) and the plugins' `player-art` folder have no row in Storage.
  * `offload.call`: one job that raises retires the worker pool for the session (test_offload.py asks for it).


## `mild-lyrics/lyrics_gui.py`: when it can go

Nothing in the program needs it since 2026-12-24: `mild-lyrics.pyw` starts the window, and the updater and both
installers know a release by that file. But every updater from 1.0.4 to 1.2.5.1 refuses a release whose archive has no
`mild-lyrics/lyrics_gui.py` ("that archive is not a Mild Lyrics release"), and an updater always takes the newest
release. So it has to be in the next one, and a copy that skips that one stays where it is, for good, once a release
comes without it. It costs 36 lines.

To take it away: delete the file. `~/mild-lyrics-archive/tests/whole.py` answers for the name in the tests, as does
`android/tools/desk.py` in the Android repository; both were tried with the file gone. A status bar set up with `lyrics_gui.py --pipe` has to be pointed at
`mild-lyrics.pyw --pipe`; say so in the release notes.

## "1 on 1" read by Genius as "One on one"

`1 on 1 対峙すりゃわかる`: the file reads 1 as "ichi", Genius writes the English. "One" goes on 1 and "on", and the
second "one" gets no time (`retime_roman`). A digit has no reading in letters to line up with; it could stand for
either. `test_roman_audit` is red for this line when the song is cached.

## A song without any cover keeps the last one on screen

`_cover_follows` (viewer/window/polling.py) passes over an empty address, since a cover often comes a moment after its
song. A song that never gets one (a file with no picture in it, here or on the phone) therefore stands under the cover of
the song before. It wants a wait, and then the picture for "no cover"; every player goes through it.
