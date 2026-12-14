# Performance: what costs what, and what was done about it

An overview across modules. Each change also has a dated section in its own module's
notes. The harness, every run's numbers and the profiles are in
`what to remind myself of/perf/` (README: `STATUS.md`; cases: `cases.py`).

## 2026-12-08: the test pass

**How it was measured.** The real window (`lyrics_gui.run`, as the launcher starts it),
1600x900 on the 240 Hz primary (dpr 1.0), on a scratch copy of the user's settings and
caches with Discord, Last.fm, updates and the HUD off. Mild Lyrics' own player played
the same songs (kept YouTube audio) from 40 s in. Measured from 20 s to 50 s after the
window was placed:

  * in the app, each second: frames swapped, `paint_onto` time (mean and p95), its
    thread CPU time, `tick` time, own memory, threads, NCS fps;
  * from outside every 0.5 s (`proc_stats`): CPU of each process in the tree (as % of one
    core), private bytes, GPU 3D % and GPU memory, and dwm's GPU %.

Laptop: i7-1255U (12 threads), Iris Xe (its GPU memory is RAM), 16 GB, plugged in.
Single runs for the screening; the changes were measured twice each, alongside the
same cases on the old code. Differences under ~5% are noise at this scale.

**Where the time goes, as set** (NCS visualiser, mesh background, AMLL, cap 240):

| | |
|---|---|
| frames | 144/s of the 240 asked |
| paint | 2.2 ms a frame (p95 3.5) |
| main process | 113% of a core, 295 MB private, GPU 40%, 170 MB GPU memory |
| NCS process (Mild Lyrics Visualiser) | 110% of a core: it draws a sphere for every frame asked, ~84/s at 12 ms each |
| dwm | 16% GPU |
| whole tree | 223% of a core, 384 MB private + 170 MB GPU |

The paint is 2.2 ms of the 4.2 ms a 240 Hz frame has, yet only 144 frames arrive:
the rest of the frame goes to Qt's own work after the paint (QOpenGLWidget's
composition into the window and the swap), which py-spy sees only as native time
inside `app.exec`. Turning multisampling off did not change it.

**What each setting costs** (one factor changed from the above):

  * Visualiser. Off: 89% main, no second process (tree 89% instead of 223%). Bloom
    and tide are cheap (96-100%). The modes drawn by the CPU at full size are the
    costly ones: bars 5.8 ms a frame (90 fps), prism 6.5 ms (88), lines 14.5 ms (56),
    halo 20.3 ms (39). The art halo's NCS ring runs its own sphere (about 97% more).
  * Background. Mesh (blobs, wash, veil), art, solid and still are within noise of each
    other. Kawarp is the costly one: 155% main (+40% of a core), 3.0 ms paint.
  * Motion. Word pop, rise, fill softness, glow, glow every word, glow long words,
    beat response and line drop each moved the paint by under 0.2 ms; depth blur 1
    was the largest (+0.17 ms, +13% main). All motion off saved nothing measurable.
  * Frame cap. 120: 103% main, GPU 32% (from 40%). 60: 52% main, GPU 21%, the NCS
    process 68%. On this screen the 240 cap gives an uneven 144, so 120 is both
    smoother and cheaper.
  * GPU drawing off: 159% main at 111 fps, 7.5 ms paint, no GPU memory; main private
    199 MB. With the visualiser off as well: 136%, 160 fps.
  * Memory use. Minimal draws on the CPU here (no GPU canvas): 77 fps, 200% main, but
    156 MB private and no GPU memory (about 380 MB less in all). Low, normal and more
    were the same within noise over a 55 s song (no browsing): see the walk below.
  * Hidden: minimised 3.5%, in the tray 5%, paused 8% (4 fps). The HUD at full adds
    6% and 9 MB.

## 2026-12-08: changes that keep the look

  * Home page: `library._norm` memoised. The home page's `liked_rows` ran five
    regexes per liked song per build, several builds a frame: 30% of the GUI thread.
    Home page paint 15.8 -> 11.6 ms, 53 -> 62 fps (library.md).
  * Crisp visualisers: `_viz_hush` dims only the band it changes. DestinationIn at
    full alpha changed nothing outside it. Lines 14.5 -> 13.1 ms, halo 20.3 -> 19.2 ms.
  * Visualiser layer: two pictures drawn into by turns instead of a new window-sized
    one each frame (about 1 ms a frame to allocate and fault in at 1600x900). Measured
    against the code with only the dimming change: lines 13.1 -> 12.0 ms (59 -> 62 fps),
    halo 19.2 -> 18.2 ms (42 -> 46 fps); bars 5.8 -> 4.6 ms (90 -> 108-116 fps) against
    the old code. The price: one more picture held while a visualiser shows (5.8 MB for
    bars at 1600x900, a ninth or a quarter of that for the modes drawn smaller), and GPU
    memory a flat ~9 MB higher (189 against 180 MB), with no growth over the run. Kept.
  * Visualiser off: its pictures (`_viz_pm`, the pool) are let go once its fade has run
    out (`_viz_drop`). Before, the last one stayed for the rest of the session. Bars on,
    then turned off at 25 s, two runs each way (cases viz_release, viz_release_old): GPU
    memory once off 183.5 -> 165.9 MB, own memory 300 -> 285 MB (medians).
  * Seek bar waveform: the song file is looked up once a second, not every frame,
    and the bar heights are kept (seek_wave.md).
  * Sing: the feed thread no longer ticks 200 times a second while paused or
    stopped, which it did for the rest of the session once Sing had been used
    (sing.md).

These free GUI time rather than CPU: the window draws as fast as it can while a song
plays, so a cheaper paint becomes more frames per second at about the same CPU.
The CPU only goes down where the frame rate is capped (Frame rate cap, or the new
Visualiser frame rate).

## 2026-12-08: new opt-in settings (perf_opts.md)

  * Visualiser frame rate (window / 5-120). At 60: the NCS process 111% -> 83%, tree
    225% -> 196%. At 30: NCS 39%, tree 135%. For the CPU-drawn modes it frees the
    window to draw faster: halo at 30 went from 42 to 96 fps, lines from 59 to 136.
  * GPU anti-aliasing (4x / 2x / off): GPU memory 170 -> 145 -> 125 MB, nothing else.

## 2026-12-08: instrumental breaks (dots)

A 45 s break in a test lyric file, visualiser off, measured inside it: AMLL, Flow and Spicy
dots and Braccato's note all cost the same, 71-76% of a core at 164-171 fps (paint ~1.0 ms).
With "hide gaps" the same: the window keeps drawing at full rate in a break for the
background, so what fills the break does not matter. A calm frame rate during breaks was
considered and not added (no saving to show).

## 2026-12-08: Sing

Sing on, the current song already split (from cache), the next one being split ahead:
Mild Lyrics Sing.exe 1.9 cores and 695 MB for the whole 85 s it took on the CPU (no GPU here);
the window 150 -> 120 fps, paint 1.87 -> 3.11 ms, the NCS sphere 72 -> 55 fps; the whole app
220% -> 439% of a core, 337 MB -> 1.1 GB private. It asks for the current song and the next
one only, the first part 7.9 s after it started, so its pace is reasonable. Sing.exe already
runs below normal priority on two threads, opted out of EcoQoS so it keeps ahead of the song;
the window's loss is the shared power budget and fast cores of a 15 W chip, not priority.
Fixed earlier the same day: the feed thread ticking 200 times a second after Sing was used.

## 2026-12-08: playback (recorded from the speakers)

Test tones through the own player, recorded by WASAPI loopback of the laptop speakers (the
monitor's display audio gives loopback nothing).
- Gapless: 177 ms of silence at the join of one tone split over two files, the same with the
  NCS visualiser on, and 169 ms with gapless off. Loading the next song ahead does not shorten
  it: the gap is the second QMediaPlayer starting its output after the first one's
  EndOfMedia (`_blend_swap(start=True)`).
- Crossfade 4 s: 4 s chosen, both heard together for 3.6 s (the quiet ends trimmed), no silence.
- Smart crossfade: hard into hard 0.71 s ("hard ends"); 4 s of trailing silence then a 5 s soft
  intro: the silence left out, 2.47 s ("in between", the intro measures 1.7 s by its rule); a
  6 s fade-out (amplitude squared to zero) was "in between", 2.43 s, since from 14 dB under
  full to 40 dB under it lasts 2.1 s, under LONG (3 s). A stream not yet on disk gets 4 s
  ("not on disk").
- Even out volume: Snowblind (Deezer -6.0) was cut 8 dB and Give You Love (-5.4) 9 dB from
  their first moment, no jump at the start. Songs Deezer has no loudness for (Trying,
  Imagination, Time) are not cut, so they play 3-6 dB louder than the levelled songs next
  to them.

## 2026-12-08: watchdog (supervise.py), with crashy.pyw supervised

- taskkill /F (exit code 1): stays closed, the watchdog exits. Correct.
- Stop-Process (exit code -1, 0xFFFFFFFF): restarted after 1.1 s, logged as a crash. A kill
  someone meant brings the app back.
- The GUI thread stuck for 60 s (IsHungAppWindow true): nothing noticed; the window stayed
  frozen.
- A real crash (an access violation, a read of address 16): back and up again ~6 s after
  it. TerminateProcess with 0xC0000409 (fail-fast): back in 1.3 s. A third crash inside
  120 s: no restart, the watchdog's "Mild Lyrics" box. All as meant. (A first try used
  ctypes.string_at(0), which ctypes turns into an OSError on Windows: nothing crashed.)

## 2026-12-08: lyric sources

Every provider asked for 12 songs (English, Japanese, Korean, Chinese, Spanish, three NCS
tracks, an instrumental), each cold: its own track id and `LS.refresh` first, so no shared
`_ONCE` answer. Found / median time:
- kugou 9 / 2.0 s, kuwo 9 / 2.2 s, netease 8 / 2.1 s, lrclib 9 / 0.13 s, bini 7 / 0.66 s,
  kublend 9 / 3.0 s, kwblend 9 / 3.5 s, neblend 7 / 2.9 s, kutriblend 7 / 3.1 s,
  kwtriblend 7 / 3.5 s, triblend 7 / 6.6 s, unison 3, lrcmodel 2. None found the NCS tracks
  or the instrumental.
- QQ: broken. Its search (c.y.qq.com/soso/fcgi-bin/client_search_cp) answers HTTP 500 every
  time; 0 of 12, 1-13 s lost a song. "blend" is built on it and found nothing either.
- Spicy and AMLL ask by Spotify id, which the test had not (AMLL found 3 by name). Spicy by
  10 real ids from the history: 10 of 10, 143-219 ms.
- Genius is off: it needs the user's token, and none is set.
- Calls made on the providers' own threads are not counted per provider (195 to
  music.163.com among them), so the per-source HTTP counts are low.

## 2026-12-08: fonts

17 fonts (the picker's list and the default), test lyrics with Latin, Japanese, Chinese,
Korean, accents, a 34-letter word and an adlib, visualiser off: paint 1.84-1.92 ms, CPU
89-96% of a core, 249-266 MB private: no font costs more than another. No boxes for missing
glyphs in any: the CJK lines fall back to the same font everywhere. Two things look wrong:
- Fonts downloaded as one static file (Poppins, Google Sans, Comic Neue, Caveat) come in at
  their regular weight, since `fetch_font` takes one file and no weight; the lyrics then look
  lighter than in Inter or Outfit. Not fixed (look, not performance).
- A word wider than the column breaks mid-word with no hyphen ("...docio / us") in about
  half the fonts.
Contact sheet and a weight comparison: `what to remind myself of/perf/out/shots_fonts2/`.

## 2026-12-08: memory over a long session (browse_walk)

Real GL window off screen, Deezer pages with their covers, logos and animated art, the
visualiser off:
- 70 pages at memory normal: own 200 MB at the start, 340 by page 20, 355 at page 70: the
  caches fill over the first ~20 pages and then hold (~0.3 MB a page after that).
- 20 song changes at memory normal: 193 -> 570 MB, still about +5 MB a song from song 8 on
  (Python's own heap 44 -> 109 MB). Song changes are still the open memory issue; half of it
  was traced to animated covers in an earlier pass.
- 70 pages at memory low: 194 -> 342 MB, the same shape, 14 MB under normal at the end
  (Python heap 149 against 166 MB). The walk driver passes `--memory normal` itself: a first
  "low" walk was really normal and was thrown away (WALK_EXTRA="--memory low" overrides it).

## 2026-12-08: Open Spotify

The user's settings with `open_spotify` on, Spotify not running. The app stayed on the scratch
home; only the `spicetify auto` child was given the real APPDATA (perf_impl patches
`noconsole.popen`), since a scratch profile has no spicetify setup:
- With a blank spicetify profile (the first try): spicetify made an empty config and nothing
  opened. The setting itself cost nothing measurable (148 fps, tree 215%).
- With the real one: Spotify opened with `--remote-debugging-port=9222`, 7 processes, about
  1.2 GB private (renderer 554 MB, GPU process 281 MB). spicetify's config and Spotify's Apps
  folder were unchanged afterwards (already applied, so `auto` only launched it).
- Spotify's window came up in front of the test window, and from then on the window drew
  ~75 fps at 6.5 ms paint instead of ~140 at ~3 ms, with dwm doing no GPU work for it. Most
  likely the occlusion rather than the setting; one run, not pinned down.
- From reading `_launch_spotify`: each port probe opens a CDP connection that is never closed.

## 2026-12-08: bugs flagged, not fixed

Found in this pass; left for a decision since they do not cost performance:
- lyric_sources: QQ's search answers HTTP 500, so QQ and "blend" find nothing (1-13 s a song).
- local_player: gapless leaves ~0.17 s of silence, the same as with it off.
- local_player: "even out volume" leaves songs without a Deezer loudness uncut, 3-6 dB louder.
- supervise: Stop-Process (-1) is restarted as a crash; a hung GUI thread is never noticed.
- memory_mode.own_memory: on Windows it reads only the window's process, not its children
  (the visualiser and worker, ~80 MB here), so the HUD and Minimal's ceiling undercount.
- fetch_font: static web fonts (Poppins, Google Sans, Comic Neue, Caveat) come in one weight.
- renderers: a word wider than the column breaks mid-word without a hyphen.
- smart_fade: a failed read is cached as known-without-ends until the file changes; each new
  song rewrites the whole ends file; a squared 6 s fade-out reads as 2.1 s, "in between".
- _launch_spotify: probe CDP connections never closed.
- Still open from before: song changes grow own memory ~5 MB a song.

## 2026-12-08: the bugs above, fixed

All but the ends-file rewrite, plus two they reported (details in each module's notes):
- QQ: its search answers again (QQ's outage, 8 of 12 songs as before); a fallback to the
  desktop client's search, best effort (it answers code 2001 after a few calls).
- Blend credit: a donor named for line ends it trimmed by a few ms, or starts it moved by under
  a frame; now only for a start moved 0.1 s or more, or an end it alone gave (lyric_sources.md).
- Gapless: the next song starts 0.17 s before the end; join 168-177 ms of silence -> ~30 ms of
  both and at most a 19 ms dip, from the speakers (local_player.md).
- Even out volume: songs without a Deezer loudness are measured from their files (ffmpeg ebur128,
  within 1.6 dB of Deezer's scale) (local_player.md, smart_fade.md).
- Watchdog: Stop-Process is not restarted; a window whose beat stops for 60 s is ended and
  restarted, "stopped responding" (supervise.md).
- own_memory: the whole process tree on Windows (memory_mode.md).
- Fonts: static families get every weight; on Linux every downloaded family is drawn from single
  weights, which stops Outfit's over-bold (lyrics_gui.md, gpu_canvas.md). Not tried on Linux.
- Long words: a hyphen where a cut falls between two letters (lyrics_gui.md).
- Smart crossfade: failed reads tried again after 10 min; a fade-out's start found by walking back
  over the falling loudness (6 s squared fade 2.3 -> 4.85 s; heard: the next song now comes in
  during the fade, 5.0 s); readings from the old rule read again (smart_fade.md).
- Open Spotify: the probes are closed.
- smart_fade's ends file: written 30 s after reads and at exit, not per song (4.7 -> 0.02 ms).
Watchdog seen on their own app (2026-12-09): GUI thread suspended at beat 18, ended 56 s later
(exit 1), new window up 2 s after, song resumed; log kept as ...-not-responding.log.

## 2026-12-09: gapless on one output

The two-player gapless could not be exact, and on streams it was worse than measured on files.
Started 0.17 s early, a stream that waits at 0:00 is heard ~0.2 s sooner than a file: both
songs sounded for 0.21 s at Easier to Run -> Faint and Don't Stay -> Somewhere I Belong, from
the speakers against the songs' own files. With gapless on and crossfade off, songs now play
on gapless_player: ffmpeg decodes, and one output gets the next song's samples straight after
the last one's (gapless_player.md, local_player.md).
- Split tone: the written stream equals the uncut tone; the speakers' level stays within
  0.2 dB across the join.
- Their Meteora streams: B starts exactly where A's sound ends. The files' own end padding
  (YouTube's m4a does not mark it: Easier to Run 10 ms, Don't Stay 20 ms, 8 of 40 kept songs
  5-22 ms) is left out at a join when at most 30 ms; before that it was a hole to -70 dB with
  any player.
- Cost: +~1 point of one core and +8.5 MB (the ffmpeg process) against QMediaPlayer. Seeks
  land faster (0.09 against 0.2 s).
- The two-player path stays without ffmpeg; its early start is now for files only.
- Flagged, not fixed: Sing's writer runs on the GUI thread, not its own, and each Sing player
  adds 1 s to quitting (sing.md).
- Fixed later that day: Sing's writer runs on its own thread; a 0.4 s busy window no longer
  silences it (was 179 ms), close() takes 0.02 s (was a 1 s time-out), and the in-app Sing
  case quits with 0 (was 0xC0000409) (sing.md).
- Sing measured after the fix (muted, interleaved 3+3, sing.md): window 114 fps against 99,
  main CPU 170% against 151% (the same per frame), and no quit crash (the old code crashed
  once in three runs).
- Crossfade turned off or on mid-song now moves the song onto the gapless player or off it
  at once. Before, after crossfade on and off again, every join stayed on two players
  (local_player.md).
- Volume: the gapless and Sing players set it on their output, heard at once, against after
  their 0.25 s / 0.2 s queue (measured with an inaudible tone: +230 ms -> ~0). Qt's own player
  (crossfade on) still applies it ~100 ms after its position (gapless_player.md, sing.md).
