# `mild-lyrics/local_player.py`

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
volume and the cut. See [sleep_timer.md](sleep_timer.md).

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
