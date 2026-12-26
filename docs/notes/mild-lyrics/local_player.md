# `mild-lyrics/local_player.py`

## 2026-12-26 — Songs shared by a paired device had no cover and no sound quality

A song handed over from the phone's own files plays here off a link. The phone's row for it has no `art` (its cover is a
`content://` picture, no use to another device) and no `q`. Until 2026-12-24 such a song got its cover from Identify songs
when it was next in the queue; links are not identified any more, so nothing filled either in.

`shared_files.py` reads both off the link itself: the same tags a file here is read by (`picture_of`, `SQ.of`), over byte
ranges. An MP3 with a 68 KB cover took 0.3 s over Wi-Fi. The song playing first, then the rest of the queue, one at a time
on a thread. The cover is kept in `local-art` under the picture's own hash, since a link is new every time the phone's app
starts. What the sender gave stays; a device that did not answer is asked again after 30 s, at the next song; streams
passed on (`src: "s"`) are left alone. No file ever goes past `MOST` (24 MB) read.

Any phone build and other computers' links work with it, so the phone does not have to send more for this. Not covered: a
cover that is only a picture beside the file, and a song that plays on the phone and is only shown here (there is no link
then; docs/notes/android-remaining.md). Test: `test_shared_files.py`.

## 2026-12-26 — The speed slider dragged

Bug: the sound stood still for 1.9 s while the slider was dragged (`local-stall`, 51 `local-rate` rows in 1.3 s). Off 1x the
gapless player decodes the song again at each change and holds its place until that is heard, so a drag restarted it before it
was. `PlayerControl._speed_soon` (viewer/window/player_control.py) sends the first step on at once and, for steps that follow
within 160 ms, only the one the slider rests at; the song plays on at the old speed meanwhile. `play_speed`, what the row and
the shortcuts read, is the slider's at every step. Measured on the real gapless player with a stand-in output, the same drag:
the longest stand 1379 ms before, 171 ms after. `set_rate` itself is as it was. Tests: `test_speed_drag.py`.

The key's slider (`set_play_key`) decodes at every step too, in fewer and larger steps; left as it is.

## 2026-12-24 — A row whose path is a link

A song handed over by Connect plays from a link, marked `lan`. `reading()` gave that link as the song's
`path`, the play log kept it, and playing it again from Recents made a row without the mark: opened as a
file, "Could not open file". `_is_link` goes by the path itself now, and `reading()` no longer gives a link
as a path. A link that will not play goes on as a stream (`_stream_instead`): the one it was sent with, else
found by title and artist, in the same row.

A crossfade to a song that would not load was started again at every look, 94 to 167 times in a row. One
retry after 1.5 s now, then that source is left alone for 60 s (`_next_lost`, `_next_held`), the song changes
the ordinary way, and `no_fade_why` says so. Test: `test_link_rows.py`. Not tried: a link that hangs instead of
being refused.

## 2026-12-24 — To the other song of a crossfade, with no gap

`song_at(t, at)` (fade_to.py): the queue's row `t` from `at`, for a click on its line in the joined column, the
song before or the one after. (`back_to` is an earlier queue.) What plays sounds on at its level
until the new song is heard, then the two change over in `TURN_S` (0.25 s), equal in power, in steps of
`TURN_STEP`. Not over the Background fade as the picture does: the sound answers a click at once. While paused, or
where two songs may not sound (`can_blend`): a jump and a seek, as before.

- The new song is the current one from the click; its clock stands at `at` until it is heard there. The fade's
  clock waits for that too (`_turn_waits`, 3 s at most), or a slow start would leave a gap.
- `fading()` does not count it, so the Crossfade pill does not flash.
- During a crossfade the player that song is already on is used again, and both go on from the levels they have,
  so clicking back and forth never jumps.
- A line of the *playing* song clicked during a crossfade: the other one now goes out from its level instead of
  being cut (`_turn_stays`).
- It is not a skip: autoplay learns nothing from it.

One output (`gapless_player`): `turn_to`, and `Joins._turn` in the writer. What sounds goes on until the new place
is decoded, then `fading["outs"]` holds every song on its way out with its level. A song sought in the crossfade
swaps its old place for the new one in 30 ms, one down as the other comes up: at full level at once they were
double for those 30 ms. At most `MOST_OUT` go out slowly; clicked faster than that, the faintest go in 30 ms.

Recorded in a private null output, two noise songs in bands of their own, both engines: before the crossfade, in
it, past its middle, back, and three clicks in a row. In 10 ms looks the power never fell under 0.48 of one song's
(0.70 in a plain crossfade), and both were heard for 0.1 to 0.2 s. On the two players the change begins 0.14 to
0.2 s after the click, on the one output 0.35 s (it decodes the place first); the old song plays until then. A
line of the *playing* song still has Qt's own seek in it: 15 ms under a third. Not tried: Sing's two players, a
stream over a slow link, casting, Windows. Test: `test_fade_to.py`.

## 2026-12-24 — How far apart a crossfade's two songs are

`crossing()` (the fade coming, with `left`) and `crossed()` (the one under way, or that brought this song
on) give `by`: the first song's clock less the second's, for `lyric_join`. Worked out from the lengths
until both sound. Two players: `_blend_by` compares where each said it was, as it said it (`_marks`, from
`positionChanged`; `position()` stands still up to 50 ms in between), and takes the median of the last 15.
One engine: `Feed.fade_by`, exact, set by the writer at the fade's first frame. Against a recording: 0.7 ms
and 0. A song handed over to is no longer read as "paused at 0:00" for its first moment (`_load(already)`).

## 2026-11-15 — Crossfade and gapless

Home ▸ Playing ▸ Crossfade (off, 2 to 12 s) and Gapless (off). Both off by
default: with both off no second player is ever made and nothing changes.

There are two player-and-output pairs now (`_pair`). One plays the song; the
spare is made at the first blend. A pair's signals count only while it is
`self.player`, so the faded-out song's end is nobody's, and the spare's error
drops the blend and leaves the song alone.

`_blend_watch`, from `_sample`, with the wall seconds left:

  * `BLEND_LOAD` (4 s) before the fade, or before the end for gapless, the
    next song is loaded on the spare at volume 0 and paused. Only when its
    source is known that moment (`_next_src`): a file, a kept heard file, or
    a link the resolver already holds. Otherwise the song ends the old way.
  * Crossfade: with `fade_s` left the spare plays and `_blend_step` (every
    30 ms) sets both volumes, equal power. Half way, `_blend_swap` makes the
    spare the player and moves the queue on through `_load(already=…)`, so
    lyrics, cover, scrobble and autoplay see a normal song change. At the
    end the old pair is stopped and becomes the spare.
  * Gapless: at the song's end `step` swaps to the waiting spare and plays
    it, instead of loading then. It is a head start, not a sample-accurate
    join: Qt gives no way to queue one source behind another.

Each side keeps its own Even-out-volume cut through the fade. A seek, pause,
skip, new queue, speed change or an error drops the blend (`_blend_drop`):
the spare is silenced and the song is at its own volume again. If the next
song in the queue is no longer the one loaded, the same. No blends in a
listen-along room (`can_blend`), on repeat-one, on the last song, or when the
sleep timer waits for the song's end.

`follow.log`: `local-blend-load`, `local-fade`, `local-blend-drop`.

Tested on fake players (volumes at each quarter, handover, every cancel, the
cuts, the second fade back onto the first pair) and on real `QMediaPlayer`s
with no audio output: with a 2 s fade three 7 s songs changed at 6.04 s and
11.04 s, one second into each next song; gapless handed over to the
preloaded player both times. Not heard: no sound was played. Two outputs are
two streams in the desktop mixer; `mixer_volume` holds every stream of ours
at the bar's volume, but how fast it takes hold of the second one, and what
a stream's link costs to load without the head start, are unmeasured.

## 2026-11-15 — Playback speed

Home ▸ Playing ▸ Playback speed, 0.5x to 2x in steps of 0.05, and Ctrl+[ /
Ctrl+] / Ctrl+0 (rebindable). Mild Lyrics' own player only: `set_rate` is
`QMediaPlayer.setPlaybackRate`, which keeps the pitch. It is not saved; a
start is at 1x.

The reading carries `rate`, and `Clock` in `lyrics_gui.py` runs at it between
readings (`position`, and the jump test in `_apply`); a reading without one
(any other player) is 1x. Qt's position is ahead of the sound by the output
delay times the rate plus the stretcher's `out_delay.stretch(rate)`, as the
editor's player already corrects (`_out_lag`).

Listening along is 1x: the room has one clock, so a share or a join puts the
speed back (`ListenAlong._changed`) and the row refuses another.

Tested on a fake player and clock: at 1.5x the clock runs 3 s in 2, a new
reading moves it by 0, another player's reading is 1x again. Not checked:
the music video at a speed, and the play log, which counts wall seconds, so
a song at 2x is logged as half heard.

## 2026-11-15 — Even out volume

Home ▸ Playing ▸ Even out volume (`home_level`, off by default). Loud songs
are turned down to one level; nothing is turned up. The loudness is the one
autoplay's order already reads (`stream_source.Loudness`, Deezer's `gain`,
about -16 quiet to -4 loud). A song louder than `LEVEL_TARGET` (-14) is cut
by the difference, at most `LEVEL_MOST` (10 dB).

Cut only, because `QAudioOutput`'s volume stops at 1.0, and where the
desktop mixer holds the bar's volume Qt's own gain is already 1. The cut is
on Qt's gain in both cases, so the mixer's bar does not move with the song.

The cut is set at once when a song starts (`_load`). The next two songs'
loudness is asked for in `_prefetch`, so it is usually known by then. When it
lands mid-song, or the setting is switched, `_sample` glides to it at
`LEVEL_GLIDE` (3 dB a second) so the change is not a jump. A song Deezer
does not have plays at full.

Tested with a fake output (cut, cap, glide, the mixer-held and Qt-gain
paths). Not heard on real songs yet.

## 2026-11-15 — the sleep timer's hooks

`stop_after`: when the song ends by itself, `step` stops and leaves the next
song cued, as a restored queue is, so Play carries on with it. Next by hand
does not trip it. `set_fade` is the timer's fade-out, multiplied over the
volume and the cut. See [sleep_timer.md](system/sleep_timer.md).

## 2026-10-27 — songs listed twice on Windows

Bug: "On this computer" showed some songs twice on Windows (not real
duplicate files). The scan walked each chosen folder on its own and keyed
rows by the path as spelled, so overlapping entries listed every file twice:
the folder picker's `C:/…` beside `C:\…`, a case difference, a folder and
one inside it, or a junction into a folder already walked. The cache kept
every spelling, so the list from it at startup doubled too. Now the walk
skips any directory whose `realpath` (normcased) it has already walked,
`set_dirs` keeps one row per `_norm` path, and `_inside` needs a separator
after the folder (`D:\Music2` is not inside `D:\Music`). Fixed without
seeing the Windows laptop's folder list (unreachable that night); tested
with overlapping, re-spelled and symlinked folders here.

## Lift — 2026-10-25

Docstrings shortened in `mild-lyrics/local_player.py` on 2026-10-25. The full text of each is kept here under its function's name; the line numbers are that day's, after the shortening.

### module docstring

**line 1** — the module docstring

> Songs on this computer, played by Mild Lyrics itself.
>
> LocalLibrary scans the chosen folders (tags through mutagen when it is
> installed, the file name when it is not); LocalPlayer plays them with
> QtMultimedia; LocalOverlay puts it in front of the usual transport, so the
> clock follows it like any other player while it is the one in use.
> Notes: docs/notes/mild-lyrics/home_page.md.

## 2026-10-30 — following the default audio output

A Windows report: one song played with the video and lyrics moving and no
sound. `QAudioOutput` is made on the default device of the moment and stays
there, so a default switch (headset, Bluetooth, HDMI) leaves Mild Lyrics
playing to a device nobody hears until a restart. `_make` now holds a
`QMediaDevices` (held so its signal is not lost), and `_outputs_changed` moves
the output onto the new default and writes `local-output`. A song that has
buffered with no audio track writes `local-silent`. Untested on Windows. Here
the null device maps to the default, so only the no-change path ran.

## 2026-10-30 — one track id per play, where the window had its own

A stream that starts before its Spotify id is found is reported under its name
key (`_key`). When the resolver's id turned up 75 seconds into
M@GICAL CURE! LOVE SHOT!, the tid changed, the window reloaded the song
(`reset_track(keep=True)`), and the new id (the 2026 album copy) had only
Apple's line sync on Spicy Lyrics. The first load had used the window's own
find (`_spotify_id`, the 2024 single), which held the community sync.

That late switch is also how a song with no id at load gets Spicy at all
(3 of the 6 in a day of follow.log went lrcmodel → `spl` that way), so it is
not dropped. `reading` holds the first id (`_tid_held`, the item object, by
`is`) only where `LS.spotify_id_known(<name key>)` names a different id: the
window asked Spicy with one already. `keep_for_lyrics` no longer overwrites
that entry, except where it holds the resolver's own previous id. A new item
in `_load` clears the hold, so the next play takes the resolver's id.

## 2026-11-02 — Identify songs (`local_identify.py`)

Settings ▸ Home ▸ Your files ▸ Identify songs (`home_identify`, off by default).
When it is on, each file is matched to a released song on Deezer, and the file is
listed, played and fetched for as that song.

- **What is asked.** The file's tags if it has a title and artist of its own;
  otherwise its file name with downloader noise removed (`[11-char id]`,
  `(Official …)`, `(Lyrics …)`, `[HQ]`, a leading track number) and split on
  " - " by the window's video cleaner. One Deezer search per file.
- **What counts as a match (`pick`).** With an artist: the same normalised title,
  the artist contained either way, and the same version words (`SS.versions`).
  From a bare name: the row's title and artist both appear inside the name. The
  length must be within `DURATION_SLACK` (3s). A bare name with no length is
  never taken.
- **What changes.** `LocalLibrary.relist` runs the scanned rows through
  `Identifier.overlay`. That makes a copy with Deezer's title, artist and album,
  its ISRC, a tid from those names (`_key`), and Deezer's cover where the file
  has no embedded picture. A folder picture or a yt-dlp thumbnail is replaced.
  The file's own row stays under `_file`, so turning the setting off shows the
  file as it was. `local.json` never holds the catalogue's answers.
- **Lyrics.** `LocalPlayer.reading` reads the overlay copy, so the window
  fetches by the identified name and tid. The Spotify id comes the usual way:
  the window's own `_spotify_id`, and the resolver's `look_spotify` with the
  ISRC, for the song playing once it is identified and for the next ones
  through `_prefetch_quiet`. While a played file is first being identified,
  `reading` gives no tid for up to `IDENT_WAIT` (4s). This avoids reloading
  the lyrics a second later under another id, the same reasoning as an
  unresolved stream.
- **When it asks.** Played files and the next one go urgent (foreground
  Deezer lane). The whole library is walked in the background lane, one ask
  per `WALK_GAP` (1s), after each scan and when the setting is turned on.
  Answers are kept in `cache/local-ids.json` by path and mtime. A miss is
  asked again after 7 days. A failed ask (offline, quota) is not kept.
- **Plays.** An identified file has a new tid, so its plays before the
  setting was turned on stay under the tags' tid.
- **Live check, 2026-11-02.** Typical downloaded names, one search each:
  4/5 found with album, cover and ISRC ("Artist - Title (Official Video)
  [id]", a numbered name, plain tags, "(Lyrics)"). `track01.mp3` has nothing
  to go on by name. A file like that needs an audio fingerprint, which was
  not built.
- Tests: scratchpad `t_ident.py`, 20 checks, Deezer faked and sockets
  blocked. `test_home_page` gives 173 ok / 2 failed, the same two with and
  without this change.
- **Length slack, later 2026-11-02.** A downloaded "Metro Boomin - Space
  Cadet feat. Gunna.mp3" is 214.3s; Deezer's Space Cadet is 205s, so the
  3s `DURATION_SLACK` threw the right row away (found through the MusicBee
  plugin, which uses the same `pick`). With an artist and an exact title, a
  file may now be off by `NAMED_SLACK` (15s) or `NAMED_SLACK_SHARE` (8% of
  its length), whichever is more. Version words still have to agree, the
  closest length still wins, and a bare name with no artist keeps 3s.
  Misses are kept with `v`; those from before (`PICK_V` 2) are asked again.
  Five downloaded files on the Windows laptop: 5/5 now, 4/5 before.
  Test: `test_identify_pick.py` (8, no network).

## 2026-11-06: the ISRC tag

`read_tags` reads a file's ISRC (`_isrc`): ID3 `TSRC` or `TXXX:ISRC` (what
ffmpeg writes), Vorbis/Opus/FLAC `ISRC`, MP4's `----:com.apple.iTunes:ISRC`
atom, WMA `WM/ISRC`. Hyphens and case are forgiven, anything else malformed
is dropped. `TAGS_VERSION` 3 reads every file again once.

Identify songs asks Deezer `/track/isrc:` first (`local_identify.by_isrc`).
The answer is believed when its length agrees with the file's to the slack
an exact name gets (15s or 8%), so a wrong tag is no worse than no tag. If
it fails, the name search runs as before. A tagged file answered by name
before is asked once more (`isrc_asked` on the kept entry). In the overlay,
the file's own tag wins over the name match's ISRC, since the tag names the
pressing the file is.
Test: `test_isrc_local.py` (31, no network).

## A stop nobody asked for (2026-11-20)

Qt's player once went to StoppedState at 0:03.8 of a stream, with no error and no
EndOfMedia, and sat there for five minutes: the position tick stops on StoppedState,
so no stall was logged, and Play/Pause saw "not playing" and called play(). Now
`_sample` arms a STOP_WAIT (1.5 s) check whenever a playing song turns Stopped and
the player's own `_stop()` was not the cause. If the same song and source are still
stopped then, it logs `local-stopped` and, for a stream, fetches it anew from
`_heard` as an early end does. Files (kept ones too) and the last 5 s are only
logged. The relay now logs `relay-dropped` when the player hangs up mid-body, to
tell a reader that gave up from a link that died.

## 2026-11-21 — streamed songs froze the clock between readings

In `_read`, the stream branch reused `held` (the audio hold the reading sends)
for the Spotify-id cache `self._tid_held`, a `(track, tid)` tuple. Every
streamed song's reading went out with a truthy `"held"`, so the Clock took
the audio as held and stopped carrying the position between readings: the
lyric time moved only when a reading landed. With the window shown that is
every 16 ms (two thirds of 240 Hz frames stood still); in the tray, every
250 ms, so the desktop lyrics moved at 4 fps while painting at 240. Measured
on their machine with the strip's rate probe (follow.log `strip`/`rate`):
in the tray, 460 of ~480 frames still and 250 ms jumps per reading. Renamed
the cache variable `kept`. In since 475bb28.

## 2026-12-08: gapless that is gapless; Even out volume for songs Deezer lacks

**Gapless.** The waiting song was played on the old one's EndOfMedia, and a QMediaPlayer told to
play is heard ~0.17 s later (Windows, Qt 6.12's FFmpeg backend): every join had the same
0.17 s of silence as with gapless off. `_blend_watch` now sets a precise timer, once the watch
sees GAP_LEAD + GAP_LOOK (0.17 + 0.25 s) left, that plays the waiting song GAP_LEAD before the
end at its own volume (`_gap_start`, follow.log `local-gapless`); the old song plays out and
its EndOfMedia hands over as before (`_blend_swap`, which finds the spare already playing).
Only with gapless on and crossfade off. Recorded from the laptop speakers (perf/out/play3,
play4: a 330 Hz tone split across two files): the join had 168-177 ms of silence; now ~30 ms
where both sound and at most a 19 ms dip. Not sample-exact: two players, two clocks.

**Even out volume.** Songs without a Deezer loudness were not turned down at all, 3-6 dB over
the rest. `_loudness(t)` gives Deezer's (`level`), else the loudness measured from the song's
file (`measure`: the home page's `measure_loudness`, smart_fade.loudness through an Edges,
kept in cache/home/measured-loudness.json): own files, and streams once kept. Both on the
same scale (Deezer's gain is within 1.6 dB of the measured LUFS). `_cut_of`, `_cut_want` and
the prefetch use it; a song still being measured starts uncut and glides down (LEVEL_GLIDE)
once its loudness lands, as a late Deezer answer did.

## 2026-12-09: gapless on one output

With gapless on and crossfade off, songs now play on `gapless_player.GaplessPlayer`. It is one
output, with the next song's samples written straight after the last one's (gapless_player.md).
`_gap_fits(src)`: `gap_one`, gapless on, crossfade off, 1x, not casting, not a song for the
Sing player, and ffmpeg found. `_load` calls `_gap_pick` around `_sing_pick` (off it first, so
the Sing player never keeps it as the plain pair; onto it after). The plain pair waits in
`_gap_whole` with its source let go.

While it plays, `_blend_watch` hands over to `_gap_watch`. BLEND_LOAD 4 s before the end, it
names the next song (`set_next(src, volume)`, follow.log `local-gap-next`). It names none
when the queue, repeat, sleep or the settings say otherwise. What was named stands through a
seek or a fresh link. `advanced` -> `_gap_on`: the queue moves on as `_blend_swap(start=True)`
did (`local-step`, caller `gapless`), loading nothing. If the song it went on to is no longer
next (the queue, repeat one or sleep changed in the last ~0.25 s), it gives way:
`step(1, ended=True)`, or for repeat one this song again. A speed change moves off it at once
(`_gap_leave`, through `_swap_player`). Turning crossfade on mid-song takes effect from the next
load. At quit, `sing_close` closes it with the Sing players.

The two-player path stays for `gap_one = False` and without ffmpeg. Its early start
(GAP_LEAD) is now for files only: a stream waiting at 0:00 was heard ~0.2 s sooner than a
file, so starting it 0.17 s early had both songs sounding for 0.21 s (from the speakers,
three runs).
Backup: `local_player.py.before-1209gapless`.

## 2026-12-09: crossfade changed mid-song: onto the gapless player or off it then

The pick above happened only when a song was loaded fresh (`_load` with nothing in hand).
Songs that go on by themselves on two players (`_blend_swap`) never are, so after crossfade
was turned on and off again, every later join stayed on two players until a song was skipped
to. Seen in their log: the gapless player at 01:46 (`caller: gapless`), crossfade on at 01:49,
and after it was turned off again, five joins (01:53-02:09) on two players (`local-gapless`).
`home_page.set_blend` now calls `gap_recheck()`, which moves the song playing at once, where it
is: onto the gapless player through `_swap_player`, keeping the plain pair in `_gap_whole`,
or off it through `_gap_leave`. This is the same as turning Sing on or off, a moment's break
at the click. It is left alone while a song loads, is cued, casts or is on a Sing player;
their own `_load` picks at the next song. This replaces "turning crossfade on mid-song takes
effect from the next load" above. Tests: `RecheckTests` (3) in tests/test_gapless_player.py.
Backups: `local_player.py.before-1209recheck`, `home_page.py.before-1209recheck`.
In the app (perf `gap_recheck`, muted, Meteora streams: smart crossfade, off at 4 s, smart at
24 s, off at 28 s, then a seek to Don't Stay's end): each change moved the song at once, and
it carried on from where it was. Its position stood still about 0.4 s onto the gapless player
(ffmpeg starting on the stream), 0.07 s off it, and 0.2 s back on. Both joins after went through
it (`caller: gapless`).

## 2026-12-12: a stream error while loading froze the lyric clock
Seen on Linux (In the End: lyrics stuck at 0:17, audio and animated art fine), but the code is shared.
`_load` found no link, so it set `loading` and stopped the old source. That old source then reported
"Could not open file" (relay 403), and `_error` treated it as the new song's, which started a refetch
under the same key. The first link then came back through the refetch branch (`_switch`), so `loading`
was never cleared. From then on, `reading()` said Paused at `_resume_at`. Each clicked line went
through the early "held" seek path and re-armed `_resume_at`, so the audio never moved there either.
Fix: `_error` ignores errors while `loading` is set. `on_resolved` takes the refetch branch only when the
key isn't the one still loading, and the first-load path clears `_refetch` too.
Test: tests/test_local_loading_refetch.py. Not caused by the direct (glwindow) presenter.

## 2026-12-12: Qt's gain is 0 at volume 0

`_level()` replaces the two `(1.0 if self._gain_one else MV.gain(...))`
spots (`_base`, `_apply_gain`). At volume 0 it gives 0 even with
`_gain_one`, so a mute (such as following the editor) holds on a new stream
that the desktop mixer has not set yet. See mixer_volume.md, same date.

## 2026-12-15: two songs through each other

Seen on Linux: Spotify played Space Cadet, and the taskbar's popup for Mild Lyrics offered its own restored queue
(Made For Love) with a Play button. Play there started it over Spotify, and the window stayed on Spotify. Causes:

- Nothing paused Spotify. Only `play_stream` and `queue_back` did (`Home.pause_spotify`), and only over the debug port.
  Now every start asked for by hand goes through `LocalPlayer._starts` -> `starting` (`LyricsView.quiet_others`) ->
  the transport's `quiet()`: Spotify and the player the window was on are paused, over the port, the bus, Windows'
  media sessions or AppleScript. Other players (a video in a tab) play on. One song following another asks nothing.
- A restored queue counts as paused for an hour (`restore`), so while its song loaded, `LocalOverlay.read` found Spotify
  playing and handed the window back: the song then played with nothing in the window steering it. `_starts` clears
  `_paused_at` first.
- The queue stayed on offer (see mpris_player.md).

Found by reading, same result: a link that landed after `stand_down` started the song over the player just picked (the
song now waits, cued), and autoplay's songs landing after the window had moved on did too (`resume_after_end`).

Spotify's sound runs on ~0.26 s after a pause, so that much can still overlap. Not covered: Spotify (or a browser)
started by hand while the own player plays; both play then, as before.

Tests: tests/test_two_players.py (private bus, stand-in Spotify); also the real window offscreen the same way, old code
and new. Not tried: the real Spotify, Windows, macOS. Backups: `.before-1215quiet`.

## 2026-12-15: a headset dropping out ended playback until a restart

See gapless_player.md, same date, for the output itself. What made it last, in `_error`: the engine's "the output would not open" was taken for a dead link, so the good one was dropped and a new one asked for. YouTube answered the new ones 403 for 20 s each, three times over, and the song was given up on, though it lay whole in the store (kept 57 s earlier). Why it refused them is not known: the same lookup was served at once ten minutes later.

- The engine's output is no longer the song's error (`_no_output`: logged; a toast only when it is paused). A kept file was deleted over it too, when it was the source.
- A link that fails goes on from the kept file when there is one (`_kept_instead`, `local-to-kept`), one event-loop turn later, not inside Qt's error signal. A new link only when nothing is kept.
- `_heard` stays at `_resume_at` while a new source loads. It took that source's 0:00, so the place was lost at the second failure.
- Play on a song given up on (`_dead`: InvalidMedia) loads it again from its place (`_again`, `local-again`), tries counted afresh; a line clicked before that is the place. Played as it stood, the dead source ended at once and the queue moved on.
- `_unasked_stop` leaves InvalidMedia alone: the error had been told, and it told it again.

## 2026-12-17: the same headset, other channels

`_outputs_changed` left early when the default output equalled the one in use. A Bluetooth headset going into or out of a call is equal to Qt, so a song opened in mono during the call would have stayed mono after it. `_out_ch` keeps the channels last seen; a change opens the output again. Why mono: gapless_player.md, same date.

## 2026-12-21: hidden folders, and lyrics that come with a file

- A scan skips hidden folders inside a chosen one, the app's own cache and the folders left out. With the home folder
  chosen, 1,463 of 8,668 rows were from hidden folders, and the kept songs were listed as `yt_<id>_a`.
- `file_words`: a .ttml, else a .lrc, of the song's name beside it, then the lyrics in its tags (SYLT, USLT, LYRICS,
  ©lyr). `Fetcher._words` shows word-timed ones at once and asks nobody; line-timed or plain ones show while the
  sources are asked, and give way only to better timing. A source picked for the song wins. (Changed
  2026-12-24, below: a word-timed file asks too, and gives way at a tie.)
- The lyric file's title, artist and album fill in what the song's tags lack, over a name read off the file name, never
  over a tag. The names the row had are kept in `own`, so they return when the lyric file goes.
- `TAGS_VERSION` 5: rows say which names are tags (`_said`), so files are read once more.

## 2026-12-21: sound quality, not the format

`sound_quality` says what a file is, not what its name ends in: FLAC 24-bit / 96 kHz, MP3 320 kbps, AAC or ALAC for an
M4A. Shown on On this computer (QUALITY, sorted lossless first), a song's page, This song, and in the lyrics view
(`show_quality`): on a small line of its own under the artist, so a long name never squeezes it out; after the name in
the backdrop layout. Under the bar or between its times it read as adrift.
- Read with the tags (`q`, `TAGS_VERSION` 6). The bitrate is worked out from size and length, less the tags and cover,
  where the header has none (fragmented M4A) or only the rate aimed at (Vorbis).
- Kept copies: from the index's size and length, as opening one takes 5 ms and hundreds are listed.
- A stream: from its link's own `clen` and `dur`. Spotify and other players do not say; nothing is shown.
- A lossy file saved again as FLAC says FLAC: its header cannot tell.

## 2026-12-24: the song before, played under the next one's name

Empire State Of Mind was on screen and Only, two songs back, was heard; the reported length (312.026 s) was Only's.
YouTube had refused a lookup a minute earlier, so the songs skipped to had no link. `_load` stopped the player for
them but left the last source in it, and a blocked lookup stays on its song, so Play started what was still loaded.
Play pressed while a lookup was still running did the same.

- `_load` with no link yet empties the player (`setSource(QUrl())`) as well as stopping it. The song then also has its
  own length, on screen and in player.json.
- `_dead` counts an empty player as given up on: Play looks for the song again (`_again`), a line clicked before that is
  held as the place, and going offline moves on to the next song here.

Tests: test_no_link_no_old_song.py (a fake player); also the real QMediaPlayer and GaplessPlayer on silent files.
Not tried: the Sing player and casting, whose empty sources were only read.

## 2026-12-24: a file's own lyrics, after the sources

A word-timed file ended the search before any source was asked. Download saves such a file beside every song it can, and
never a Spicy Lyrics sync (`words_for_file` puts another source's in its place), so a downloaded song showed a
stand-in for good. Of 89 downloaded songs, 52 have something as good or better already kept here, 29 of them from Spicy Lyrics.

- `Fetcher._words`: the sources are always asked. Theirs is used when its timing is as good as the file's or better;
  the file's stays when theirs is worse or there is none. At a tie nothing in the file says which is better, and the
  sources' own order has already chosen among theirs.
- The file's lyrics show while the sources are asked, unless something as good is at hand (`_at_hand`): then they would
  flash by and be swapped. Every source is asked on the first walk: with words found, no retry follows.
- To use the file anyway: Use on "Your file" in the song page's Sources, for that song (`picks.json`, name `file`), or
  Settings ▸ Sources ▸ "Always use a file's own lyrics" (`file_first`, off) for every song that has them, whatever
  their timing. Both are in `_pick_key`.
- `pick_ids`: a source picked on the page of a song that is not playing was kept under the Spotify id its page had
  looked up, and a file plays under its own id, so the pick was lost. It is now kept under both.
- `preview_body` follows the same rule, so a song's page agrees with playing it. `file_words.KNOWN` is what was last
  read of each file, for the page's rows.
