# `mild-lyrics/music_video.py`

## 2026-10-22 (night) — the video on the song's clock; seek freezes; 60 Hz

Bugs:
- videos lagged after a seek or a skipped section: the picture froze, then jumped.
- the one-video pre-fetch seemed to do nothing.
- on a 60 Hz monitor videos ran at a much lower frame rate than on a 240 Hz one.

Direction: map the video onto the song, so it is known which parts actually need fetching. Decided: re-encode (rather than seek at cuts) and, while a file is not ready, stream and then swap.

**Why it froze.** With a whole file played on `runs`, a seek's landing was only noticed at the next 250 ms poll, and the learnt lead added `+0.5`. So the disk lead settled near 0.75s, and the picture was then held paused while the audio caught up. `swap()` also restarted a just-downloaded file from 0 and waited for a poll. Measured with `memory/bench/mvbench.py` (real `MusicVideo`, real file, offscreen, real time):

| From a whole file (before) | worst gap between frames | first frame |
|---|---|---|
| seek forward / back / forward | 0.77 / 0.91 / 0.94s | — |
| through a mapped cut (`_cut_go`) | 0.16s | — |
| start | — | 0.57–1.2s |

**Why the pre-fetch did little.**
- The map waited for the lyrics (`self.body`).
- The next song's map gave up after 2 minutes without its link.
- At the change of song, `wish()` dropped the new current video until `_mv_find` returned.
- A half-downloaded next video was streamed whole from YouTube.
- Whole videos were fetched even when no map existed (and so nothing was shown).

**60 Hz.** A new frame rebuilt the wall only when `now − _scene_at ≥ 1/30`. At 60 Hz, steps are 16.7 ms apart, so that passed on the 2nd step only when jitter fell the right way; otherwise it waited for the 3rd. Simulated with ±0.6 ms jitter: about 20 fps at 60 Hz, against 30 at 240 Hz. Every 60 fps video was halved everywhere.

**Now: song-clock files.** YouTube's video-only formats are fragmented MP4s whose head carries a `sidx`: segments of 4–7s, each starting on a keyframe.
- `index_of` reads the head (64 KB).
- `pieces(runs, song_len, video_len)` lays the song's seconds out in order as `(a, b, shift)`, with `None` where the video has nothing. It switches half way between stretches, as `shift_at` does.
- `needed` picks the segments those cover.
- `Store` jobs `(vid, pieces)` fetch only those segments into `<vid>.frags`, written where they sit in the video and left sparse. The file must keep its whole length (`truncate`), or ffmpeg will not seek it.
- `build` cuts each stretch exactly (`-ss/-t` per input), puts black where the video has nothing, and concatenates to the song's length. It writes 640 wide, libx264 veryfast crf 26, a keyframe a second, at `nice 19`, threads 2. The result is `<vid>-<hash>.song.mp4` plus `.song.json` (covered, cuts, fps, length). The frags are deleted after the build.
- A parts file has no frame rate to read up front, so `probe` tells it from one second of frame times.
- With no ffmpeg/ffprobe (some Windows installs), the Store downloads whole videos and plays them on `runs` as before.

Checked on `tsmPCi7NKrg` (303s video), song 186s with an intro and a cut:
- fetched 19.2 of 26.2 MB, built in 6.6s, 6.9 MB;
- a 75s file took 2.2s to build;
- frames land within one frame of the source moment (testsrc's clock in the test: exact).

**Playing one** (`_sync_song`):
- Seeks aim `leads["song"]` on (starting at 0.1s, learnt) and keep playing, with no hold.
- `QVideoFrame.startTime()` rides with each frame. A frame shows only within `DRIFT` of the song, and the one at the seek's target is its landing.
- A cut is in the file: its effect goes on a timer and the frame at the cut switches the picture. `_switched` now puts an effect at full height by the switch even if its timer fired late.
- The first frame of a new source re-syncs at once (`_resync`), not at the next poll.

| Song-clock file (after) | worst gap between frames | first frame |
|---|---|---|
| seek forward / back / forward | 0.069 / 0.067 / 0.067s | — |
| through the cut | 0.046s | — |
| start | — | 0.17–0.20s |

**Window.**
- The order is pick → map → job.
- The sound map runs as soon as there is a song source. Captions wait for the lyrics, and with no lyrics yet, "no map" waits instead of stopping the video.
- `_mv_map_next` waits for the next link for as long as that song is next, then queues its job (`mv_next_mapped`).
- At a change of song whose key and length match the pre-fetched next, its job carries straight over.
- `_mv_find` shows a built song file without any lookup when `kept_map` and the Store's length give its plan.
- Events go to follow.log as `who: "video"`: `pick`, `map`, `next-pick`, `next-map`, `fetch` (segments, bytes against the whole), `built` (seconds, size), `shown` (song/file/stream, seconds after the change), `seek`, `landed`, `store-error`, `build-failed`.

**Frame rate.** `video_period`: one rebuild per new frame, at the video's own frame time (learnt from frame times, ≥1/60) less half a refresh. Fades rebuild at 1/60. In the simulation: 30 at 60 Hz and at 240 Hz for a 30 fps video, 60 for a 60 fps one at 60 Hz. `_rgb` halves only frames wider than `WIDE` (1.0 ms a frame at 720p, 2.6 ms full size at 640).

Not done: a real-window run in the headless KWin at 60 Hz (the gate is checked by simulation). Captions-only videos still can't be pre-fetched, since their map needs the next song's lyrics.

Tests: test_music_video (102), test_mv_window (10).

## 2026-10-22 — music videos behind the lyrics

Goal: music videos in Mild Lyrics. Decided: as the background; Mild Lyrics' own player only (other players optional since 2026-11-07, below); up to 720p.

It is Settings ▸ Background ▸ **Music video** (`music_video`, off by default). It is not a Background mode. At first it was one (`bg: "video"`, the art wall under it); the same day it became a setting, so the chosen Background (art, mesh, solid…) shows whenever there is no frame. That covers Spotify playing, no video found, no way to keep it in step, and the parts of the song the video lacks. `video_wall()` says when a frame is the wall, and `scene_flat` is false then, so a lean solid wall is not a one-pixel fill. It is off in the clear modes, and its row is hidden there. A saved `bg: "video"` loads as `art` with Music video on.

**Finding the video.** `find` does a yt-dlp flat search for "<artist> <title> official music video"; `pick` takes:
- the song's own words (the title before any bracket);
- a length from the song's −10s to +240s (videos add intros, not minutes);
- no lyric, audio, visualiser, live, cover or remix uploads, nor fan lyric/translation uploads in other languages (가사, 해석, 歌詞, letra, legendado, paroles, vietsub…);
- never a "- Topic" channel (YouTube's audio-only uploads);
- the artist's own channel first; otherwise only a verified channel (`channel_is_verified`) that titles it the official video.

The first version took any channel naming the artist, and the screen showed TURN UP OR DIE over a fan's Korean lyric video (`ev9ceMMxAFE`, channel "현"). A fan's "(Official Video)" upload (Harlem Fetty's Trap Queen) is still a fan's. Picks are kept per track in `~/.cache/mild-lyrics/home/videos.json` for a week, with `v: PICK_V`, so the first version's picks are made again. Checked live: TURN UP OR DIE → none (its only own upload is "(audio)"); Dreamflasher, Superhero, Shape of You, Hello → the official videos; Trap Queen → `bKq4L5vLtsY`, not the fan upload.

When the playing track is itself a hand-picked upload (`meta["upload"]`: YouTube tab, pasted link), that upload is the video and its clock is the audio's.

**A still picture is no video (later the same day).** Goal: notice when most frames are the same, e.g. Take Me To The Beach, whose pick (`p7DnxRRuqzM`, ImagineDragons' own channel) is its cover for 167s. `moving(info)` reads the video's storyboard: YouTube's frame previews across the whole video, the `sb2` level being one 10×10 sheet, a frame every ~2s. `still_share` shrinks each frame to 8×8 with Qt (no numpy needed) and counts the frames within `STILL_OFF` (8/255) of the most usual one. At `STILL_SHARE` (60%) or more, the upload is passed over. `find` now looks at `ranked()`'s best three in turn. No storyboard, or one that cannot be fetched, is not a no.

Measured on sb2:

| Upload | Frames like the usual one | Usual distance |
|---|---|---|
| Take Me To The Beach (still) | 100% | 3.6 |
| Superhero | 0% | 25.7 |
| Dreamflasher | 1% | 14.3 |
| Shape of You | 0% | 20.2 |

The next candidate for that song was its "Amazon Music Songline" live session, so sessions, Songline, unplugged, Tiny Desk, interviews, commentary, rehearsals and "in studio" uploads are now refused too. Take Me To The Beach → none (the chosen Background shows); Believer, Hello, Shape of You unchanged. `PICK_V` 3 asks earlier picks again.

**Keeping it in step.** Album time maps to video time through `yt_captions.stretches`: the same caption anchors that move lyrics onto a video's clock, read off the lyrics on screen. With no captions, a video within `SAME_LEN` (3s) of the song runs on its clock; otherwise there is no video, rather than a picture that drifts. The muted player (`QMediaPlayer` + `QVideoSink`, no audio output) is kept in step from `LyricsView.poll` → `mv_step` → `MusicVideo.sync`. Measured on 720p googlevideo streams, offscreen:
- A seek sent before the first frame is dropped.
- A seek takes 2–5s to land; re-sending before it lands stalled the picture for good (one frame in 12s).
- `setPlaybackRate` on video-only playback jumped the position (+2.3s in one second), so it is not used.

So:
- `sync` seeks once, aimed `lead` past the audio. `lead` starts at 5s and is learnt from how long seeks take, carried over between songs.
- It waits for the seek to land (`LAND`), then pauses the picture while it is ahead and plays it when the audio reaches it.
- Frames are shown only while the picture is within `DRIFT` (0.35s), so the wrong moment never shows.

Superhero on the real window offscreen: map +40.9s from its uploaded subtitles, first frame 9.4s after the song started (search + link + one seek), then 0.3s from the audio.

**Seeking and pausing (later the same day).** Bug: sometimes after a seek or pause the video stopped playing entirely.
- A seek's landing was told by the picture moving again, but a seek made while the picture was paused (you paused, or it was held ahead) never moved. So it waited `LAND` (8s), sought again, and waited again, for good.
- A seek back while playing left the picture far ahead. It was held there until the audio caught up, which could be a minute of a still picture.

Now:
- Paused, the picture seeks straight to the audio's moment and waits for nothing.
- Playing, every seek also plays, so its landing can be seen.
- Only a seek's own lead is held. Anything further ahead is sought like anything behind.
- A hold lasts until the audio is within 0.05s, not within `DRIFT` (playing picture still pauses only past `DRIFT`, so small wobbles don't stutter). When the audio is nearer than the next 250ms poll, a timer lets go on time.

Scripted on a real 720p stream (pause, seek while paused, play, seeks forward and back), it ended 0.02–0.07s from the audio every time. A seek took 5–10s to settle on that connection, with the last good frame showing meanwhile. Tests: a fake player that, like Qt's, only moves while playing (test_music_video, 4 more).

**Frames.** `QVideoFrame.toImage()` off the GUI thread crashed in `qImageFromVideoFrame`: the decoder moves on from the buffer. On the GUI thread it costs 2.6ms at 720p. So `_frame` maps the frame there and copies its NV12/I420 planes (~0.3ms), and one worker converts them with numpy at half size (BT.709 limited range; 640×360 is all the wall uses). numpy is the lyrics app's optional "liveviz" dependency. Without it, or for another pixel format, it is `toImage()` on the GUI thread, at most 15 times a second.

**The wall.** `scene_layer` draws the newest frame, cover-cropped, at 0.75 opacity under the usual veil and glow. A new frame rebuilds the wall at most 30 times a second (`_scene_vgen`). Measured at 1280×720 on the CPU (scene_div 1): 1.36ms per build with a frame, 0.33ms with the cover.

Tests: tests/test_music_video.py (21).

## 2026-10-22 (later) — pre-fetching, cuts, the visualiser, and start-of-track stutters

**One video ahead** (asked: "be 1 music video ahead at all times, with the entirety of the current and next one loaded, limit the network speed"):
- `Store` downloads whole videos to `~/.cache/mild-lyrics/videos/`: the current song's first, then the next one's (`_mv_next_song`, from Mild Lyrics' queue; picked ahead by `_mv_find_next`).
- Downloads use 1MB ranged requests, capped at Settings ▸ Background ▸ **Video download speed** (`mv_speed`, default 2 MB/s). A stopped download keeps its `.part` and resumes from it. The folder is kept under 600MB, oldest first, never the wanted ones.
- Picks are now kept by `song_key` (name), since the next song has no track id yet.
- A video on disk plays from the file. One still downloading plays from YouTube, and `on_mv_stored` swaps it to the file when it finishes (`MusicVideo.swap`).
- Measured from disk: first frame 0.13s, a seek playing again after 0.09s (YouTube: 2–5s). Seek leads are learnt per kind (`leads[disk]`, 0.3s floor on disk).
- On the real window offscreen (6 MB/s for the test): both videos were on disk 17s into Superhero, and the next song's video showed 0.94s after the track changed, in step, with no frame over 16ms (about 10s before this).

**Cuts** (asked: an effect where the video has a part the song does not, NF – HOPE at 2:55). Their feedback, in order: a cross-fade was not enough; "some sort of zap/static effect"; "make it a setting"; the static was "too static-y — search up what good video cuts could be used here" (five sources, at least); and pauses before the video carried on, then a small pause before the effect.

Settings ▸ Background ▸ **Video cuts** (`mv_cuts`): `flash` (default), `dip`, `zoom`, `glitch`, `fade`, `cut`. What the sources say:
- Cuts and dissolves are most of what editors use; restraint is the advice, and "exploded zooms" distract (Music Connection, Synthesia).
- Dip to black/white marks a scene or time change, and a flash marks "a big change" (Neil Chase Film).
- Glitch suits music clips, zoom energetic edits, a fade sincere ones (Submagic).
- A music-video editor's flash/strobe cut alternates the two clips for ~20 frames on the beat (Creative COW). The strobe was left out: rapid flashing behind lyrics is hard on photosensitive viewers.

So the effects, all short: a white flash, a dip to black, a 14% zoom punch settling back, a glitch (the picture torn in a few bands with red/cyan fringes, no noise). `FX` holds (rise, fall). Dip is dark by the switch; the others go up as the seek is sent, stay up until the new picture lands (`fx_switch`), and fall from there.

The pauses, and what fixed them:
- **Seeking only once the song had crossed the cut.** Now `sync` notices a known cut `CUT_LEAD` (0.35s) ahead and bisects for the exact second (`_cut_b`).
- **The poll is 250ms.** From a file, a `QTimer` sends the seek (`_cut_go`) `DISK_LAND` (0.1s) before the cut, aimed 0.1s past it, so it lands at the cut with no hold. Until then the picture keeps the old shift (`_cut_sent`). From YouTube, it seeks at once and holds, as before.
- **A frozen frame before the effect.** The effect now starts with the seek, not when the new frame arrives.

Measured on the real window offscreen, Shape of You from its file through its cut (album ~178.8s, +6.27s → +7.44s), then a 2s pause: no gap between new frames over 150ms except the pause itself. After resuming, the first new frame came at 63ms, and the picture was 0.13s from the audio.

Where the video has no picture for a part of the song (`_outside`), late frames are ignored and the picture goes out (and comes back) under the same effect.

Sources: musicconnection.com/do-it-yourself-videos/5/; neilchasefilm.com/?p=11504; submagic.co/da/blog/6-best-video-transitions-that-famous-creators-use; synthesia.io/post/video-transitions; creativecow.net/?p=165666.

**Visualiser over video** (`viz_on_video`, default off): `viz_live()` is false while a video is the wall.

**Stutters at a track's start** (reported even with no video). Measured on the real window offscreen with a 4ms paint loop and a watchdog grabbing the GUI thread's stack:
- numpy was imported on the GUI thread by `live_audio.want` → `audio_analysis.usable` (~45ms). It is now imported on a thread 2s after the window opens.
- The rest happened inside Qt calls while background Python threads (yt-dlp: video searches, page checks, the resolver's next songs) held the GIL, which the GUI thread waited up to the 5ms default switch interval for every time a paint called back into Python. No Qt player call took over 2ms.

| `sys.setswitchinterval` | frames over 16ms, first 25s | video shown after |
|---|---|---|
| 5ms | 15–17 | 16–19s |
| 2ms | 10–11 | 13–18s |
| 1ms | 6 | 12s |
| 0.5ms | 4–5 | not within 25s |
| Music video off, 5ms | 3 | — |

`main()` sets 1ms.

Tests: test_music_video (49).

## 2026-10-22 — "it doesn't find a music video for a lot of songs, e.g. The Search by NF"

The Search does have one (`fnlJw9H0xAM`, NF's own channel, with uploaded subtitles), and `find` picks it today. Their videos.json had `thesearch|nf` kept as "" from 03:57. `find` skipped a candidate whose page lookup raised (YouTube's bot check or a dropped connection), and with every candidate skipped it returned "", which the Finder kept for a week. Now:
- a lookup that failed is raised, not returned as "";
- the Finder keeps nothing for it;
- the window tries again 30s later (`_mv_retry_at`);
- `PICK_V` 4 asks every earlier pick again once.

The rest of their 24 "none" picks looked at were right. Change and Nate by NF have no video, only NF's "(Audio)" uploads and fan-made ones. Alien (Lucidious) and To My Younger Self (Britton) have only lyric videos on their own channels. Scared of the Dark's top results are a fan edit and a lyric video. "Be the Same" is by NF!, not NF.

The search now asks for the first credited artist and the title without its brackets ("(feat. …)", "[with …]"), not every artist and the whole title; `pick` still checks the full credit.

Test: test_music_video (50).

## 2026-10-22 (late) — YouTube's bot check; The Kill (Bury Me)

The Kill's official video (`8yvGCAvOAfM`, the band's channel) is found by the search. The page lookup that came next answered "Sign in to confirm you're not a bot", and then so did every video, even ones that worked earlier (Superhero, Shape of You), on every player client. This IP was flagged, from that night's test runs plus the app's own count: a search, up to three candidate page lookups, the stream lookup twice (player and Store), caption lookups, and the same again for the next song.

Done, kept small on purpose (end of session):
- `find` no longer fetches each candidate's page. `still_thumbs` compares YouTube's three preview frames (`i.ytimg.com/vi/<id>/mq1..3.jpg`): a still cover differs by 0.0, Superhero/Dreamflasher/Shape of You/The Kill by 18–65.
- A "not a bot" answer stops music-video lookups for 30 minutes (`BLOCKED`).
- A failed lookup is retried after 10 minutes, not 30s.
- `PICK_V` 5.

Next session (done):
- `stream()` keeps its answer per video until ten minutes before the link expires (`_STREAMS`), so the player and the `Store` share one lookup. The Store asks `fresh=True` for a link that went stale mid-download.
- `yt_captions.captions` uses only links a lookup already gave (`LINKS`). `_asked`, which fetched a page of its own, is gone. With none in hand nothing is kept, so a later play looks again.

Still open:
- `MILD_COOKIES` for `_ytdl`, for using a browser's cookies.
- While flagged, Mild Lyrics' own audio streaming fails too: the resolver's `_audio` is the same lookup.

Tests: test_music_video (52).

## 2026-10-22 — videos with no captions, by their sound (Leave a Light On)

Bug: some music videos never played because they could not be matched, those without subtitles, e.g. Leave a Light On. Tom Walker's pick (`nqnkBdExjws`, his own channel) was right, but it has no captions, uploaded or automatic, and runs 208s against the song's 186s. With nothing to anchor on and more than `SAME_LEN` of difference, `clock_map` gave None, so the chosen Background showed.

Now `audio_map` finds the video's sound in the song's (at first only when captions gave no stretches; see the end of this section):
- `stream()` keeps the smallest sound-only link from the lookup it already makes (`AUDIO`), so this asks YouTube for no extra page. A video played from disk, picked in an earlier session, costs one `stream()` lookup the first time (memoised, and blocked while `BLOCKED`).
- ffmpeg decodes that link (1.3MB for this one, 0.4s, not under `mv_speed`) and the song from `own_source()` (what our player plays: a file or its stream), both mono at 11025 Hz.
- `audio_analysis.match`: chroma rows every 46ms (log, centred, unit length). Each 12s of the song, every 4s, is compared against every place in the video by FFT. Each window's best three places become candidate shifts, and a Viterbi pass picks one per window, or "not here" (`MATCH_MIN`), paying `MATCH_JUMP` per change. Without that, choruses repeated in the song pull windows to the wrong one (they score 0.9+ there too). A stretch has to cover three windows (20s). Each stretch's shift is refined to a fraction of a row over its whole span, and where two meet, the cut is the row where the later shift starts matching better.
- The map is kept in `youtube-captions/<vid>.audio.json` per song length, for `KEEP_FOR`. A miss is not kept, since the player's source may still have been the last song's. The window maps again when the player's source changes, and a result read off an old source is dropped (`mv_mapped` carries `(body, source)`).

Measured, real audio:

| Pair | Best score per window (median / max) |
|---|---|
| Leave a Light On, song vs its video | 0.973 / 0.986 |
| Song vs three other songs, and those against each other | 0.10–0.27 / ≤0.32 |

So `MATCH_MIN` is 0.6. Leave a Light On → one stretch, the whole song, +12.505s, 1.1s from the two links. The same audio spliced as tests: an inserted 6s break gives two stretches with the cut within 50ms; a removed 20s gives the earlier shift less 20; another song's talk as an intro and as a skit is skipped; another song gives nothing.

Known limit: when the part a video lacks ends inside a chorus the song repeats, that stretch can match an identical later chorus instead (right sound, wrong footage until the next cut).

At first captions came first and the sound was asked for only when they said nothing. The same day the sound became the default: `clock_map` now tries the sound first, then captions (where it is not found, or there is no song source), then the same-length rule. Uploaded subtitles lead by ~0.2s, so the sound is the more exact of the two, at one small download per video. Not yet compared against captions on a video that has both.

Tests: test_music_video (67).

## 2026-10-22 — the next video was not really ready (Mansion, Medicine)

Bug: the next video did not seem to be fully pre-fetched. From videos.json and the videos folder's file times:
- **Two keys for one song.** The next song is picked under its queue title. Once it plays, the catalogue's name has been merged in ("Mansion" → "Mansion (feat. Fleurie)", "Medicine" → "Medicine (feat. Conor Maynard)"), so the current-song pick missed the kept answer and searched YouTube again at the change of song. For Medicine both searches gave `2uRgIkytZRw`, already on disk, so only the search showed (a few seconds). For Mansion they differed.
- **Two lengths.** The next song's pick used the queue's length (323s). The current one used `meta["length"]`, the player's duration, which for a moment after a change is the last song's (or 0, which turns the length rule off). So the prefetch refused the 294s `w899-JWhPtQ` (more than 10s short), kept "none", and fetched nothing. The current pick took it, and it downloaded as the current video (done 11s after the change).
- **The sound map** (earlier today) decoded the video's sound and the song's at the change of song, about a second more.

Now:
- `song_key` leaves out credits ("(feat. …)", "[with …]", "ft. …"), so both picks share one answer. Version names ("(Acoustic)") stay in.
- The pick and the map use the queue item's own `ms`, so the current-song pick asks what the prefetch asked.
- `_mv_find_next` also makes the next song's sound map (`_mv_map_next`): its link from the resolver (it fetches songs coming up, so this waits up to 2 minutes for one) or its file. `audio_map` keeps the map on disk, so the change of song reads it.
- `stream()` holds a lock around the lookup, so the Store and the next song's map, asking at once, share one lookup (checked: two threads, one lookup).

With one length, Mansion now gets no video, since its 294s video is more than `length − 10s` short of the 323s song. That rule predates sound matching (loosening it is still open).

Tests: test_music_video (68); the window side checked on the real `LyricsView` methods with stand-ins (the queue's length used, the next song's map made with its link and length).

## 2026-10-22 — "own channel" means the Official Artist Channel (Mansion)

Mansion's pick, `w899-JWhPtQ` "NF- Mansion (music video)", was on "NFRealMuic". That is not NF's channel (confirmed). NF's is NFrealmusic. It was taken as NF's own only because its name starts with "nf".

Before deciding, the 29s it is short were checked (asked: "ends/starts may be left out if there's absolutely no lyrics, or (barely) even audio there"). By the sound match it is the song from +0.04s, stopping at song time 291.6s of 323.3s. The missing end holds five lyric lines ("Is that me or the fear talking?…" cut off, "It's lonely" ×2, "Oh, yeah, it's lonely", "Inside this mansion" at 318.3s), at −6 to −10 dB against the song's −7 dB average. Only the last 2s are silent.

yt-dlp files both the ♪ Official Artist Channel badge (`BADGE_STYLE_TYPE_VERIFIED_ARTIST`, icon `OFFICIAL_ARTIST_BADGE`) and the plain ✓ as `channel_is_verified`. `_read_artist_badge` wraps its `_extract_video` so each search entry also carries `channel_is_artist`, read off the renderer's `ownerBadges`. That is the same search, with no extra lookups. `ranked` takes a channel as the artist's own only when it is named for a credited artist and:
- has the ♪ badge; or
- is a ✓ VERIFIED channel ending "vevo" (FettyWapVEVO);
- with no badges to read at all (a later yt-dlp), the ✓ stands in. A name alone never counts.

A verified label calling it the official video is still taken as before.

Search for "NF Mansion official music video", live: NFrealmusic ✓♪ has only "(Audio)" and other songs. Everything else is unbadged (the NFRealMuic upload, a lyric video, an "[Unofficial Music Video]", a fanmade one, a reaction). So Mansion → none. Leave a Light On: Tom Walker ✓♪, while 7clouds and BBC Music are ✓ only, so → `nqnkBdExjws` as before. `PICK_V` 6 asks earlier picks again.

Tests: test_music_video (74).

## 2026-10-22: autoplay's art tracks are no video

Bug: HIGHEST IN THE ROOM showed one picture, a ladder in the clouds, for the whole song. It had come from autoplay's YouTube Music radio. That radio only queues `MUSIC_VIDEO_TYPE_ATV` rows (`stream_source`), which are YouTube Music's art tracks: the release audio under a still cover. Each one carries its `yt` id, so the queue item looked like a hand-picked upload, and `_mv_find`/`_mv_find_next` used it as the video directly. That skipped the search, and with it the still check. In follow.log the pick was `Gs5WlUzk_Ec` with one stretch covering all 176s, and the whole download was 1.4 MB, against 37 MB for ZEZE's real video. `still_thumbs` reports it as still.

Now `picture_of(upload)` keeps the song's own upload only when its preview frames move; otherwise the Finder searches as for any other song, and the sound map puts that video on the art track's clock. Each answer is kept in memory for the rest of the run, except an unreadable one, which is asked again. A hand-picked "(Audio)" upload with a still cover is now searched past in the same way.

## 2026-10-22: collab uploads (Heathens)

Bug: Heathens got no video, though `UprcpdwuwCg` is the official one and came first in the search. It is a YouTube collab upload. yt-dlp gives its channel as "Fueled By Ramen and twenty one pilots" with no badges at all (`channel_is_verified` None, no `ownerBadges`), so it was neither the artist's own channel nor a ✓ calling itself official. The co-owners are in the byline's Collaborators dialog (`longBylineText` → `showDialogCommand` → `listItemViewModel`s), and each has its own badge as an `attachmentRuns` image: `AUDIO_BADGE` for the ♪ Official Artist Channel, `CHECK_CIRCLE_FILLED` for the ✓. `_collab` reads that list into `collab`, and `ranked` checks each co-owner with the same own-channel rule (`_own`) a single uploader gets. A ✓ on any co-owner counts for the "official" fallback. PICK_V 7, so the week-long "none" picks are asked again.

## 2026-10-22: lower-Hz panels still showed fewer frames

Bug, again: videos rendered at a lower frame rate on a lower-refresh monitor, even where the refresh was not below the video's rate. The first fix (the gate below) did not fix it. Measured with a run of the real app on Understand (BoyWithUke, `T2fjQrsKbAM`, 23.976 fps song-clock file).

**Measured: the real window in the headless KWin at 60 Hz** with a real-use gui.json (GPU auto = on, mesh, amll), offline, scratch XDG dirs, and a fake own-player clock. The window found and showed the built file itself. Harness: `memory/bench/mv60/` (`run.sh OUT SECONDS START`, `an.py OUT`).

| frames/s | before | after |
|---|---|---|
| decoder (sink) | 24.0 | 24.0 |
| converted to pictures | 11–14 | 24.0 |
| on screen (distinct) | 11–14 | 24.0 (3,2,3,2 refreshes each) |
| one conversion, wall (CPU 2.7 ms) | 70–84 ms | 4.2 ms |
| GIL held by others (probe thread) | 86% | 1% |
| GUI thread CPU | 18% | 18% |

With GPU drawing off, the same run already gave 24.0, at 1.7 ms a conversion.

**Cause: the GIL was held through the swap.** `LyricsView.event()` was a Python override ending in `super().event(ev)`. The window's UpdateRequest arrives through it, so Qt's whole repaint ran inside that call with the GIL held. On the GPU canvas that includes the swap, which waits for the next refresh: about 14 ms of every 16.7 at 60 Hz, against about 4 at 240 Hz. `_rgb` lets go of the GIL around each numpy operation and then needs it back, so the converter got about one turn per refresh. At 60 Hz that is more than a frame's time, and `_next` was overwritten. py-spy `--gil --nonblocking`: 56% of the GIL-holding samples were at that `super().event` line. Every other Python thread (yt-dlp, layout-ahead, audio analysis) waited the same way.

**Fix:** the override's work is now `saw_event`, called from `_WakeFilter`, an event filter on the window. A filter returns before Qt delivers the event, so the delivery and the swap run with the GIL released. Mouse moves and activation still wake the frames (checked in the same harness). Test: test_music_video, "the window leaves event() to Qt".

**The gate, changed first, kept.** `video_period` waited a whole frame time less half a refresh. On the refresh grid that rounds up to whole refreshes and leaves no room to catch up after a late step. It also learnt its frame time from converted frames, so with the drops above it read 69–81 ms instead of 42. It is now half a frame time less half a refresh. Simulated with arrivals jittered 4 ms and steps up to 4 ms late, frames lost per second, old → new:

| | 60 Hz | 144 Hz | 240 Hz |
|---|---|---|---|
| 23.976 fps, learnt exact | 1.1 → 0 | 0 → 0 | 0.2 → 0 |
| 23.976 fps, 10% long | 4.0 → 0 | 2.5 → 0 | 2.3 → 0 |
| 29.97 fps, 10% long | 0 → 0 | 2.3 → 0 | 2.9 → 0 |
| 59.94 fps, 10% long | — | 8.3 → 0 | 6.8 → 0 |

Test: "no frames lost under 2x the refresh".

## 2026-10-22 — The bot-check block survives restarts

`BLOCKED` lived only in memory, so every start asked YouTube again: four "confirm you're not a bot" errors per launch on the Windows laptop, which they had to restart many times that evening because of the soundcard crash. Each of those asks keeps the flag up. `_blocked` now writes `{"until": …}` to `<cache>/youtube-blocked.json`, and `_load_block` reads it back at import. A value more than 30 minutes ahead is ignored. Checked across two runs with the cache in scratch.

## 2026-10-22 — The flag was on the IPv6 address only

Songs still did not play on the Windows laptop after the flag "should have lifted". A probe from the desktop for the same video: IPv4 (shared by both machines) answered, IPv6 ("Sign in to confirm you're not a bot") did not. Both machines have their own IPv6 address in the same /64. Python and yt-dlp try IPv6 first, so every ask went out on the flagged address. An earlier probe that "passed" had gone out over IPv4.

`_blocked` now returns True on the first refusal and sets `V4_ONLY` for 30 minutes. `stream_source._ytdl` then passes `source_address: "0.0.0.0"`, and `_audio_cli` passes `-4`. `_audio` and `stream()` ask once more straight away. A refusal over IPv4 sets `BLOCKED` as before. Both are kept in youtube-blocked.json (`until`, `v4_until`). The audio link is signed for the IPv4 address (`ip=` in sparams), but googlevideo served it over IPv6 too (206 both ways), so the player needs nothing. Checked with a fake yt-dlp (none / IPv6 flagged / both, plus a restart) and for real: 5QqXXjDKNP4 was refused over IPv6, then answered over IPv4 in 3.1s total. test_music_video 111, test_autoplay 38, test_home_page 184/1 (the known cache check).

Same evening, a race in that fallback: the window asks for up to three songs at once (current plus prefetch). All three were refused over IPv6 together. The first refusal set `V4_ONLY`, and the second then read as a refusal over IPv4 and set `BLOCKED`, 0.3 s later, before IPv4 had been tried. `_blocked(e, v4)` now takes whether that ask itself went out over IPv4 (read before the ask). Checked with a fake yt-dlp and three concurrent asks: all three played over IPv4, nothing blocked. They confirmed playback works on the laptop afterwards.

## 2026-10-22 — No song-clock videos on Windows: the Store's redirected AppData

On the Windows laptop every build failed: 53 `build-failed` in half an hour, the same key every 10 s, no reason given. ffmpeg itself is fine there (winget Gyan 9.0.1; a 30 s build of the same parts ran in 2.6 s with exit 0). Mild Lyrics runs on the Microsoft Store's Python, and new files it makes under AppData go into `%LOCALAPPDATA%\Packages\PythonSoftwareFoundation.Python.3.13_…\LocalCache\Local\`. Python sees them at the usual path. ffprobe and ffmpeg do not: `…\AppData\Local\mild-lyrics\videos` does not exist for them. Fix: `noconsole.real_path` (`os.path.realpath`, which Python's docs give for exactly this; for a file not made yet, its folder's) on everything handed to ffprobe/ffmpeg here, in `audio_analysis.decode`, on the animated-cover frames folder, and when a folder is opened in the shell. The Store also stops after `TRIES` (3) failed attempts per item, counted only while the item is still wanted. A failure now logs `build-error` with the reason (probe, not covered, or ffmpeg's stderr). Not yet seen working on Windows: the next build there will show it.

## 2026-10-23 — "It's not finding a lot of music videos"

Their example was Sign of the Times (Harry Styles). Here, home/videos.json held 149 "none" against 194 picks, and follow.log had 61 of 129 songs with no video. One search each, as `find` makes it, for Sign of the Times, See You Again, Stressed Out and Treat You Better: all four are found by today's `ranked`. Each turned-down result is a live cut, an audio or lyric upload, or a TV/fan channel, as intended. Of the 149 cached "none", 113 came from older picker versions (PICK_V 2–6), so they are asked again when the song next plays. Only 36 came from v7.

- `ranked(..., why)` records why each result was turned down (length, topic, title, not-it:<word>, artist, channel:<name>, or still picture). A miss logs `no-video` with the result count and reasons, so the next one explains itself.
- An empty search raises instead of returning "": that is "couldn't ask", not "no video".
- A "none" is kept `KEEP_NONE` (1 day), a pick `KEEP_FOR` (7 days).

Also limiting videos that night: YouTube had flagged both their addresses, so even a picked video could not be streamed (`stream()` is a player-page lookup). Videos show only for Mild Lyrics' own player, by design. Test: test_mv_misses.py (10; real search results in tests/fixtures).

## 2026-10-23 — Visualisers are no video

Reported with a screenshot: One Night Only (Trivecta) had a "music video" that is a visualiser. The picture is black with a logo, a dotted ring that pulses, and the cover in a corner. It is `InKdCj_4BZs` on Trivecta's own verified channel, titled with nothing but the song's name, so `NOT_IT`'s "visuali[sz]er" never saw it. `still_thumbs` passed it because it only turned down a picture that is identical in all three previews (mean difference under 4), and the ring and the corner cover changed between them.

`still_part` measures instead the share of the picture (32x18 cells) that is alike (every channel within 12) in all three previews. First it trims letterbox and pillarbox bars: edge rows and columns that never change and are one colour, black or not (Three Days Grace's Animal I Have Become has red bars). Measured on preview frames only, with no page lookups. The 150 current picks in their videos.json plus 12 "official music video" results score 0.00–0.37; the top is The Living Tombstone's animated lyric video at 0.37, and Portishead's Roads, a performance in a very wide frame, is 0.25 once trimmed. Visualisers: One Night Only 0.83, three more among their picks (Soma 0.77, I Don't Trust Nobody 0.61, Space Flute 0.50), and 7 of 12 "official visualizer" results at 0.46–1.00. The other five visualizer results are footage (0.00–0.43) and look like a video anyway. `STILL_PART = 0.45`, and `still_thumbs` is True from there. That covers `find`'s top three, and `picture_of` for a song's own upload. PICK_V 7→8, so every saved pick is asked again on its next play. test_music_video 112/112 (with made-up frames: a visualiser, plain footage, footage in black bars and in red bars), test_mv_window 10/10.

## 2026-10-24 — A longer title is another song

Reported with a screenshot: Lost (Linkin Park) showed "Lost IN THE ECHO" as its name, and the video pick for it was `co4YpHTqmfQ`, the LOST IN THE ECHO official video. The sound match refused the video, so it never showed, but the pick was saved. `ranked` took any upload whose title held every word of the song's, in any place. `_titled` now wants the words as one run with only punctuation, the artist's words or `FILLER` ("official", "video", "mv", "hd", "feat"…) on either side. Apostrophes are dropped only inside a word, so 'Dynamite' and 'Sign Of The Times' keep their quotes as separators. Checked: Linkin Park - Lost (Official Music Video), BTS 'Dynamite' Official MV, PSY GANGNAM STYLE(강남스타일) M/V, YOASOBI「夜に駆ける」, Calvin Harris - Feels … ft. Pharrell pass; LOST IN THE ECHO for Lost and Blur - Song 2 for "Song" do not. PICK_V 8→9. test_music_video 112/112, test_mv_misses all passed, test_mv_window 10/10.

The name came from the same flaw in two other places, in `stream_source` and `lyric_sources`; see lyric_sources.md, 2026-10-24.

## 2026-10-27 — An album's track under a title card is no video

Mice on Venus (C418) showed `KdOD0fZs_XU`, "Minecraft Volume Alpha - 11 - Mice on Venus", on C418's own channel. It is the record put up in 2011, with slow game footage under a burned-in title banner and store badges. Every rule passed it: own channel, the song's words on their own, the length right, and footage that moves. The tell is the track number standing as a segment of its own. `TRACK_NO` turns such titles down ("track-number" in the no-video reasons), unless the song's own title also reads that way ("22"). Checked: Taylor Swift - 22, blink-182 - All The Small Things, Ariana Grande - 7 rings, and "… | 4K" still pass. PICK_V 9→10. test_music_video 117/117, test_mv_window 10/10, test_mv_misses all passed.

## 2026-10-28 — The song-clock file's head first, and both sounds decoded at once

The slow loads in follow.log came from three waits, one after another. On UNDEAD the sound map took 31.6s, so the first picture (the stream) came at 31.6s and the song-clock file at 52.0s. On Roar of the Jungle Dragon 101 MB was fetched at the 2 MB/s cap, about 50s, and it was skipped before it was built. The other builds took 7–10s (12 measured).

**The map.** `audio_map` decoded the song's sound and then the video's sound, each as one ffmpeg read over the network, and only then matched them. The two now decode at the same time. An `audio-map` row gives the seconds of each decode (`song`, `video`) and of the `match`, so the next slow map shows which part it was.

**The head.** The current song's parts are now fetched in song order, starting a second before where the song is (`song_order`; the pieces it has already passed go last). When the whole file is more than `HEAD_GAIN` (12s) away, `head_plan` picks an end for a head file. That end is where the song should be once the whole file is up (the bytes left at the rate seen, plus `build_rate` × the song's length), times 1.25, plus `HEAD_PAST` (10s). Once the head's segments are in, a side thread builds `<key>.head.mp4` (`clip`: black before its start, so it is on the song's own seconds like the whole file) and `head(key)` fires. The window shows it over the stream while the song is inside it (`on_mv_head`), and the whole file swaps in as before. `_job` waits for the head's ffmpeg before building, because the parts file goes once it is built (Windows will not delete a file that is open). `_tidy` removes a head once its whole file exists. `build_rate` is learnt from each build, starting at 0.06 s/s.

The ranged reads stay what they were (one link, ≤8 MB groups). Only their order changed, and there are no more page lookups. If the song gets past the head before the whole file is up, the head file has nothing for that part: the picture fades to the wall until the swap. A seek back before the head's start does the same.

Test (offline, testsrc served locally, the song paused at 40s, the whole fetch about 8s): the head is up at 2.6s and the whole file at 8.5s. The head's 50s is the video's 55s to the frame. test_music_video 131/131, test_mv_window 14/14.

## 2026-10-29 — Short films (Thriller)

Thriller had no video. Its official upload on the artist's channel is the short film (`sOnqjkJTMaA`, 822s), and `ranked` turned it down on length: a video could be at most 240s longer than the song (358s). The artist's "Shortened Version" (`4V90AmXnguw`, 202s) is shorter than the song, so it was turned down too.

**The pick.** A video longer than that is now taken if it calls itself the video or a short film (`FILM`: "Official 4K Video" passes, plain titles do not) and is under `FILM_MAX` (45 min). It ranks after every video the song fits in. `find` allows these only where the sound can be matched and ffmpeg can build a song-clock file (`long_ok`). Without ffmpeg the whole video would be fetched, and without a sound map a film has no clock anyway. Picks are not re-asked (`PICK_V` unchanged), since a "none" is kept for a day only.

**What the film's sound is.** The film is a re-edit of the album track, not one copy of it. Its own intro and dialogue come before the song (273s in), chorus 1 is cut where it was and comes back in the zombie dance (580s), and the rap is in the graveyard (379s, after the dance's music). The choruses are heard again over the end credits (741s). The groove repeats, so the same song window scores 0.85 at the dance and at the credits.

The old matcher gave chorus 1 to the credits. It also filled 153–184s (chorus 2, which the film lacks) with the shift on either side, which re-showed 315–345s of footage it had shown 40s earlier. In all, 38s of footage was shown twice.

**Matching.** `match`'s Viterbi now has a "not here" state for each shift instead of a single one. The not-here state remembers where the video was, so a jump out of it still pays for its distance. A change of shift costs `MATCH_JUMP` plus `MATCH_FAR` (0.5) × the distance in video lengths, so of two equal copies of a chorus the nearer one wins (the dance, not the credits). After the cuts are placed, each stretch's ends are trimmed to where its own shift still sounds alike: rows averaged over `MATCH_EDGE_S` (4s) above `MATCH_EDGE` (0.4). In the film its own parts scored 0.6–0.9 and wrong places 0.1–0.3. A part the video lacks is therefore a gap between stretches, not borrowed from a neighbour.

**Pieces.** `pieces` still switches half way across a gap and still fills before the first stretch and after the last. It now fills only with footage no stretch shows itself and no earlier fill has used. Where nothing is left, the piece has no shift and the picture fades to the wall, as at a video's end. A hole under `REFILL` (1.5s) is filled anyway, so there is no fade for a second. This applies to caption maps too. Forward jumps (a video adding a break) are unchanged; only a backward jump across a gap can leave a hole.

Thriller, measured on the real sounds: 315s of the song's 358s are on film. Its intro shows the film's walk out of the theatre (224–273s). The fades are 152.8–191.2s (chorus 2 and after) and 107.5–112.3s. 1.8s of footage is shown twice, all at cut seams (it was 38.3s).

Checked against four songs with kept sound maps (Beat It, 7 Years, Happy, Dai Dai): the same shifts. Cuts moved only between shifts less than `DRIFT` apart, which shows no cut. The 7 Years cut moved 12s inside a quiet passage, but its two shifts are 0.1s apart. test_music_video 139/139 (8 new: the film pick, the dance over the credits on synthetic chords, no footage twice, the short-hole refill), test_mv_window 14/14, test_mv_misses green.

## 2026-10-29 — Lead-ins before tails (Thriller 2:26)

The film plays the verses one after another: verse 2 ends at 346.8s in the video, and verse 3 ("They're out to get you", the song's 187.1s) is sung at 349.4s. The song has chorus 2 and the bridge between them (146.6–187s). `pieces` gave out fills in song order, so verse 2's tail claimed everything up to verse 3's trimmed start (353.0s). Chorus 2 ran 6.2s of footage that had no place there: the film's run-in and verse 3's first line. Then the wall covered the line itself at 187s.

All lead-ins (footage before a stretch's own first second) are now given out before any tail. The film's run-in to a part belongs to that part. The picture now fades at 146.6s, exactly where chorus 2 starts, and comes back at 185.0s on the run-in, so "They're out to get you" is in sync. Verse 3's stretch still starts 3.5s late (the 4s edge window over a seam that sounds like both sides, about 0.45–0.5 each). Its lead-in now covers that.

On the real sounds, the other seams switch within 0.6s of where the film's sound changes (88.96, 217.97, 264.89, 300.42). Of the 436 kept sound maps, only Thriller's plan changed. test_music_video 140/140 (1 new), test_mv_window 14/14, test_mv_misses green.

## 2026-11-07 — Video players: other players too

Settings ▸ Background ▸ **Video players** (`mv_players`, `--mv-players`): `Mild Lyrics` (the default, as before) or `all players`. With all players, `mv_step` takes any player's song: Spotify, a browser, MusicBee and so on. It is looked up by title, artist and length, the same way as for our own player. A browser playing a YouTube video passes its id (`meta["yt"]`) as the upload, so the video itself is checked first.

Matching by sound needs the song's own audio, which another player never gives us. `_mv_other_sound` asks the stream resolver for it: once per song, in the prefetch lane (`want(t)`, not `now`). A heard file (`_heard_file`) is used first and needs no lookup. Mapping waits while the lookup runs, for up to `MV_SOUND_WAIT` (20s). After that, or with no resolver, the video is mapped by captions, then by equal length, as before. A new link rests `MV_LINK_REST` (3s) before it is decoded, since fresh links 403 for ~1.6s. If the sound arrives after a captions map, it maps the video again.

So each song from another player costs one more YouTube lookup than with our own player (the song's audio as well as the video), which counts towards the bot check. For other players the next song is not fetched ahead (`_mv_next_song` reads our own queue), and the local queue's length is not used for their song. The video follows the player's reported clock, so the player's own position error shows in the sync (Firefox SMTC, KDE Connect mirrors). Unconfirmed live. test_mv_window 22/22 (8 new: off by default, one sound ask, a wait without a map, a map by the sound, captions with no resolver), test_music_video 140/140, test_mv_misses green.

## 2026-11-07 — Other players: matched by their sound as heard

Another player's song is now matched by its sound off the mixer, the visualiser's tap (`live_audio`: that app's sink-input monitor on Linux, the output loopback on Windows). The resolver lookup above is only the fallback. Each song has a `MV.Heard`: the tap's blocks are laid on the song's seconds where the player's clock (`Clock.position(t)` at the block's stamp) said it was when they were heard. So the player's reporting lag is part of the shift, and the picture follows what is audible, not what the player says. Silent blocks are dropped, so a muted stretch never wipes what was heard before.

Order for another player's song (`_mv_other_src`):
- A kept map (`kept_map(heard=True)`: a heard one under `<len>h`, else our own player's sound map): used as it is, with no tap and no lookup.
- While under `HEARD_FIRST` (20s) has been heard: captions, then equal length, as before.
- After that, `heard_map` every `HEARD_AGAIN` (30s) more. It matches what has been heard so far against the video's sound (decoded once per video, `_SOUNDS`). `pieces` stretches the last shift over the parts not heard yet. `settle` snaps a shift within `SETTLE` (0.08s) of the last match's onto it, so a map that only grew keeps its plan key and its built file.
- The resolver's sound is looked up instead when the tap cannot run (`can_hear`), at the "minimal" memory setting (a Heard holds the song at 11 kHz, ~10 MB for 4 minutes), after `HEARD_DEAF` (30s) played with under 3s heard (muted, or no stream found), or after `HEARD_GIVE_UP` (45s) heard with nothing found.
- At the change of song, a map with `HEARD_KEEP` (70%) of the song heard is kept under `<len>h`. Our own player never reads that key, since it carries the other player's lag.

The tap now has a `raw` hook and an `analyse` flag. `steer_live_audio` runs the mixer tap for the video alone (no analysis) while the visualiser is off. One tap serves both, which Windows needs: soundcard's single thread runs one loopback at a time. Blocks heard within `HEARD_SKIP` (1s) of a song change are dropped (the last song's tail). The Windows loopback hears the whole mix, so notifications and voice chat can spoil a match; that is where the give-up fallback matters.

`QUIET` (1e-8 rms) is the silence floor. A muted stream's monitor records exact zeros. Volume is cubic, so a player at 10% is ~1e-4, and 1e-4 would have thrown it away. Measured on the real tap: my own `paplay --volume=655` stream (−120dB, inaudible), 45s of synthetic chords behind a video with a 5s intro. Blocks averaged 1.3e-7 rms, 23.4s were heard in 30s, and the shift came back as 4.965 (the tap's ~35ms capture latency). The match took 0.04s. Not yet run against a real player. test_mv_heard 19/19 (new), test_mv_window 31/31 (9 new), test_music_video 140/140, test_live_audio_home 10/10, test_mv_misses green.

## 2026-11-07: verified channels without the ♪ badge

femtanyl's ALL THE TIME (`ZlKSjeYIxr8`, channel "Femtanyl") had no video: the channel has the ✓
but not the Official Artist Channel badge, and the title has no "official". `_own` now also takes
a verified channel whose squashed name equals an artist's exactly. Prefix matches still need the ♪
or a VEVO name, so a verified "NFrealmusic" without the badge stays refused. PICK_V 11.

## 2026-11-08 — A still cover caught mid-fade

Solar Eclipses (Hollywood Principle) showed `VKRYgZVXDMc`, the cover held for the whole song with a fade to black at the end. The whole fetch was 1.09 MB for 209s. `still_part` scored it 0.07. The first two previews match, but the third was taken during the fade and is the same picture at 0.77 brightness, so no cell stayed within 12.

`_even` now rescales a preview that is darker than the brightest one, but only where the rescaled preview then matches the brightest in `STILL_FADE` (0.95) of its lit cells, so that it is a fade and not a dim scene that moves. A preview below `STILL_DIM` (mean 6) or more than `STILL_GAIN` (3×) darker is left alone. Gain on its own does not tell a fade from motion: Playboi Carti's meh (`nMDOSLEVdBw`, a dark wall with one moving figure) has a preview 1.31× darker, against Solar Eclipses' 1.29×. Rescaling every preview lifted meh from 0.44 to 0.50, past `STILL_PART`.

Measured on 500 saved picks (v9+, mq1-3 thumbnails only, no page lookups): the fade match is 1.00 for Solar Eclipses, and the best real video is 0.89. With the gate, Solar Eclipses goes from 0.07 to 0.99, one pick moves from 0.25 to 0.24, and nothing else changes. PICK_V 11→12. test_music_video 143 (a cover dimmed in one preview; dim footage), test_mv_window 31, test_mv_misses all passed.

## 2026-11-24: slideshows

NI4NI (Vylet Pony) showed `Yiy-plVqG64`, the artist's own "【Music】NI4NI » For the Official ULTRAKILL Cybergrind OST" upload: a few still pictures, a new one in each preview, so `still_part` passed it. Its picture stream is tiny for its size: 3.29 MB for 259s at 720p60 (itag 298), 0.11 bits a pixel a second. The five kept 720p30 fetches (itag 136) run 0.6–1.0, and the lowest of the 12 fetches in follow.log (52 KB/s, format unknown) is ≥0.45 if it was 720p.

`find` now looks up each candidate that passes the previews with `stream()` (the lookup playing it makes anyway, kept per video, so a kept pick costs no extra ask) and passes over one under `SLIDES` (0.2) for the next. `rate_of` takes filesize over length, else vbr/tbr; no size or shape means no answer, and the video is kept. Only 12 fetched picks were available to calibrate against, so the margin above the threshold is thin on data. A slow pan over stills would encode higher and still pass. PICK_V 12→13. test_music_video 144, test_mv_window 31, test_mv_heard 19.

## 2026-12-13: "Fetching music videos lags out the entire application" (Linux)

Measured each fetch step on a worker thread, with a fixed bit of Python work (or a 4 ms timer) timed on the main thread. Laptop: i7-1255U (2 P-cores, 8 E-cores, 15 W), switch interval 1 ms as the app sets it.

| step | main-thread effect |
|---|---|
| yt-dlp `stream()` / `find()` | timer p99 7 ms, max 18-25 ms (the 10-22 fix holds) |
| ffmpeg audio decode, numpy match | none |
| Store download (2 MB/s) | none |
| **song-clock build (ffmpeg)** | **Python work 1.5-2.1x slower for the whole build (13-16 s per 2 min of song); 2.5x with two at once** |

**Cause:** `nice 19` only decides who runs first. ffmpeg starts a decoder per stretch (`-i`), each with a thread per core, plus x264 and filter threads. On a 15 W hybrid chip that pulls every core's clock down, the GUI thread's too. PyQt releases the GIL in C++ calls (checked: `QThread.msleep` lets a Python thread run), so the direct-present swap is not part of it.

**Fix (Linux only; Windows unchanged):** `_quiet()` adds SCHED_IDLE and, on a hybrid CPU, pins ffmpeg to the E-cores (`_slow_cpus()`: cores whose `cpuinfo_max_freq` is under 85% of the fastest). `build_args()` gives each input decoder, x264 and the filter graph one thread. Same harness, old vs new code, 3-stretch 120 s plan: old 9.9-12.3 ms during the build against about 6 ms idle (1.5-2.1x); new 6.3-8.0 ms (1.0-1.3x). The cost is the build: 30-36 s instead of 13-16 s. The stream plays meanwhile, and `Store.build_rate` now starts at 0.3 on Linux (measured 0.26-0.3), so the head-file plan is right from the first song. Things tried along the way: E-cores + SCHED_IDLE with ffmpeg's own thread counts left about 1.6x; 2 threads was not clearly better than that. Backup: `music_video.py.before-1213mvlag`.

Not yet checked in the real window (a frame trace with `MILD_FRAME_TRACE`, needs a restart).

## 2026-12-13: Video sharpness (from PR #12, with a setting)

`WIDE` is set by `set_width()` from the app's Video sharpness (`SHARPNESS`, `width_for`). It replaces `SONG_W` for song-clock files. Above 1280 wide, `FMT` asks for 1080p. The slideshow rating still rates the 720p H.264 stream, because `SLIDES` was measured on that. Whole downloads are `<vid>.1080.mp4` when sharper, and song-clock keys include `WIDE` when it is not 640, so 640 copies are not reused. `.frags` already reset on a change of itag. The folder limit is 3x `KEEP_BYTES` when sharper. `h264_nvenc` is tried first where `/proc/driver/nvidia` exists (Linux), then libx264, then mpeg4. `_rgb` is 16-bit fixed point in 120-row strips, at most 2/255 off the float maths and much faster at 1080p. The Linux build-lag measures (`.before-1213mvlag`) are kept, so 1080p builds on this machine (libx264, one thread, E-cores) will be slow. Backup: `music_video.py.before-1213prs`.

## 2026-12-14: "Music videos render at like 10 FPS sometimes. And seeking makes them catch up really slowly." (Linux, Video sharpness 1080p)

Their app was at 103% CPU, the GUI thread at 88%, with Video sharpness at 1080p (from PR #12) and the 12-13 one-thread E-core builds.

| per new 1080p frame | cost |
|---|---|
| numpy `_rgb` on the worker, idle | 38-49 ms |
| ...while the GUI thread runs Python (switch interval 1 ms) | 100-230 ms: every numpy step waits for the GIL |
| the wall's CPU rescale of the frame (`scene_layer`), 1920x1200 | 10-16 ms (63 ms at a 2.0 device scale) |
| Qt's own `QVideoFrame.toImage()` | 13 ms on a real frame, and it holds the GIL (PyQt) |
| Pillow's matrix convert | worse under the GIL (1.3 s) |
| copying the planes out (`_frame`) | 0.7 ms |

So frames came at ~5-20 fps, and late. Fewer, whole-frame numpy steps halved the GIL wait but stayed over 100 ms, so the conversion was moved to the GPU instead.

**Now:** with a GPU canvas (`mv.gpu`), `_frame` hands on `Planes` (the copied YUV planes, no conversion). The new `video_gl.py` uploads them as GL_LUMINANCE / LUMINANCE_ALPHA textures, as wide as their strides, and converts BT.709 limited range in a shader, inside the GL painter's native painting. `_paint_scene` draws a whole frame first (`live`), and `scene_layer(live=True)` then holds only what goes over it (flash/dip, the 25% ink, the veil, tint and glow) on transparency. A new frame no longer remakes it. Glitch and zoom go through the same `_video_frame`. Raster painters (browse pages, the CPU canvas, fades over the wall) call `Planes.image()`: numpy, halved past 960 wide (~6 ms), made once per frame.

Measured in the real `LyricsView` against an offscreen wayland GL context, on a real decoded 1080p60 frame:
- `_paint_scene` per new frame: 2.2 ms (old: 63 ms at a 2.0 device scale);
- the live and baked walls differ by a mean of 0.65/255;
- the shader against numpy `_rgb`: a mean of 0.2/255.

A GL failure is kept in `video_gl._BROKEN`, and everything falls back to the picture path.

**Seeks catching up slowly:** at 1080p60 a one-thread E-core build runs at ~0.9x the song's length (a 376 s video was still building after 7.5 min). Builds go one at a time, so later songs played from the YouTube stream, where a seek takes 2-5 s. The 600 s build timeout (which killed long builds and began again as mpeg4) is now `max(600, 3 x song length)`. Build speed itself is unchanged. Measured for 15 s of 1080p60 on the E-cores, under SCHED_IDLE:

| x264 | time | GUI Python slowdown |
|---|---|---|
| veryfast, 1 thread (now) | 14.3 s | 1.19x |
| superfast, 1 thread | 11.4 s | 1.17x |
| superfast, 2 threads | 7.0 s | 1.40x |
| veryfast, 4 threads | 7.0 s | 1.49x |

No Intel VA-API driver is installed here (only radeonsi/nouveau/d3d12), so h264_vaapi is not an option.

Backups: `music_video.py.before-1214mvgpu`, `lyrics_gui.py.before-1214mvgpu`; new `video_gl.py`. Shared code (the GPU canvas is used on Windows too: DXGI's painter is flipped, which `draw` handles through `paintFlipped`), so send it to Windows. Not yet seen by the user in the real app.

Later the same day: "some characters in the lyrics are getting messed up". Letters were sheared into diagonal stripes ("This", "Match point"). `video_gl` set `GL_UNPACK_ALIGNMENT` to 1 for the planes and left it there. Qt's GL engine uploads 8-bit pictures (Grayscale8, odd widths) assuming the default 4, so their rows slid sideways. Reproduced offscreen with a 301-wide Grayscale8 image drawn after a frame: striped (max diff 255), and identical after the fix (diff 0). `upload` now sets it back to 4.

## 2026-12-15: a fan's film set to the song is no video (Fly Away)

Reported: Fly Away (TheFatRat feat. Anjulie) showed "some random Minecraft video". The search's first result is TheFatRat's own upload (`cMg8KaMdDYo`), but it is a visualiser (`still_part` 0.82), so `find` passed it over, as decided on 2026-10-23. Next was `GQa-ESnI9ZI`, ZAMination's "“Alex and the Dragon” [VERSION A] Minecraft Animation Music Video", then Squared Media's "(Minecraft Animation) [Music Video]" and Erik GT's "Cars 3 TheFatRat Music Video". `ranked` takes a ✓ channel that calls it the official video, which is meant for labels, but `OFFICIAL` matches "music video" alone, and large fan animators have the ✓ too.

Two checks now, both only for uploads that are not on the artist's own channel (`_by_artist`, collab co-owners included):
- `FAN` in `ranked`: minecraft, roblox, fortnite, fnaf, gacha, sfm, amv/gmv/mmv/pmv, fan made/video/animation, parody, unofficial ("Unofficial Music Video" matched `OFFICIAL` too). Not where the song's own title has such a word. Logged as `fan:<word>`; no lookup.
- `_other_kind` in `find`: a title without "official" whose YouTube category is known and is not Music is passed over, logged as `category:<name>`. The category comes from the page `stream()` already looks up for each candidate (`KIND`, beside `RATE`), so there is no extra ask.

Categories looked up live: the three fan films are Film & Animation, Gaming and Film & Animation. The label uploads (1theK, HYBE LABELS, SMTOWN, JYP Entertainment, riserecords) are all Music. Enemy on League of Legends' own channel is Gaming, which is why a title saying "official" is let be.

Fly Away → none now (the chosen Background shows). Believer, Palette (IU) and The Other Side (Memphis May Fire) came out unchanged in a live run. Known limit: a ✓ fan channel filing its film under Music, with none of the `FAN` words in the title, still passes. PICK_V 13→14. New tests/test_mv_fan_videos.py (8, offline, real search rows); the old finder fails it with `GQa-ESnI9ZI`. The older test_music_video / test_mv_* are not in the Linux tree, so they were not run.

Backups: `music_video.py.before-1215fanvideo` and this note's. Not OS-gated: send to Windows. Not yet seen by the user in the real app.

## 2026-12-19: GPU frames on an OpenGL ES context

Under the direct canvas, NVIDIA (615.78, Wayland) gives an OpenGL ES 3.2 context. PyQt's GL 2.0
functions are desktop-only, so `video_gl._Ctx` failed with "no OpenGL 2.0 functions", went
`_BROKEN` for the run, and every 1080p frame went back to the numpy converter while the GUI
thread held the GIL. `_CtypesGl` loads the same ten calls through `getProcAddress` (all in GLES 2;
GL_LUMINANCE textures included). In headless KWin on the RTX 4060: `gpu` true, 24.0 frames painted
a second for a 23.98 fps file, GIL waits 1% of the time, process CPU 0.39 of a core (1.14 with the
converter). Canvas framebuffer checked against ffmpeg's frame at the same second: same picture,
upright.

`video-rate` follow.log row (who "video"), every 10s of a playing video: `decoded`, `taken` (frames
accepted), `painted` (distinct frames painted), `paints`, `fps` (the file's), `gpu`, `hz`. A
slideshow shows up as the stage where the count falls.

## 2026-12-24

- `music_video/choosing.py` `ranked`: The official video among YouTube's results: this song by this artist, not a lyric video, a live cut or a cover, and a length the song fits in (videos add intros, not minutes; with `long_ok`, when its sound can be matched, a short film calling itself one comes last). Only from the artist's own channel (named for them, with the ♪ Official Artist Channel badge, or their verified VEVO), or a verified one that calls it the official video: a fan's upload titled "(Official Video)" is still a fan's upload, and so is a verified animator's "Minecraft Music Video" (FAN). Never a "- Topic" channel (audio), nor an album's track numbered in its title (an upload of the record under a title card). `why` gets (id, reason) for each result turned down.
- `music_video/show.py` `_frame`: Copy the frame's planes out here, convert them on the worker -- or, when the window draws on the GPU, hand them on as they are (Planes, video_gl: 2026-12-14). toImage() off this thread read a buffer the decoder had moved on from (a crash, 2026-10-22); on it, 2.6ms a frame at 720p. Copying the planes costs ~0.3ms. Without numpy, or for an odd pixel format, it is toImage() here after all, at most 15 times a second.
- `music_video/show.py` `layers`: What the wall shows, bottom first, as [(image, opacity)]. Across a cut the picture before it is held until the new one has landed. Then, by `effect`: flash, dip, zoom or glitch (fx()) cover the change; fade cross-fades it, and fades the picture in and out; cut just changes.
- `music_video/store.py` `Store`: The current song's video and the next one's on disk, fetched at a capped speed. A job (vid, pieces) fetches only the segments the song uses and builds a song-clock file; a bare vid (no ffmpeg) downloads the whole video. `ready(key)` once one is done: plan_key(), or the vid. The current song's parts come in the song's order from where it is, and `head(key)` says a file of its next stretch is up while the rest is fetched (notes 2026-10-28).
- `music_video/store.py` `_quiet`: Low priority and no console window, for ffmpeg. On Linux nice 19 alone was not enough (2026-12-13, i7-1255U): a build's dozens of threads pulled every core's clock down, and the GUI thread's Python ran 1.75-2.5x slower while it ran. Now SCHED_IDLE, on the E-cores only.
- `common.PICK_V`, what each version got wrong: v1 took fan lyric videos, v2 a still cover with audio under it: Take Me To The Beach; v3 kept a failed check as "no video" for a week: The Search; v5 took a channel only named like the artist: "NFRealMuic" for Mansion; v6 passed over collab uploads, label and artist: Heathens; v7 a visualiser, one picture with a pulse over it: One Night Only; v8 a longer title holding the song's words: LOST IN THE ECHO for Lost; v9 an album's track uploaded under a title card: "Minecraft Volume Alpha - 11 - Mice on Venus"; v10 passed over a verified channel without the ♪ badge: femtanyl; v11 a still cover whose third preview was mid-fade: Solar Eclipses; v12 a slideshow of a few stills, each preview a new one: NI4NI; v13 a verified animation channel's Minecraft "Music Video": Fly Away.

## 2026-12-25: from PR #17 (TheX24)

The PR fixes the same fault as 2026-12-19, OpenGL ES under the direct canvas, by asking for every GL call by name on every
platform. Kept as it was here: by name on ES only (`drawing/gl_calls.py`), so Windows and macOS are not changed. Taken
from the PR, all in `video_gl.py`:

- a plane shorter than its texture is refused, as GL reads off a bare pointer on ES and would go past its end;
- GL's unpack alignment goes back to 4 after a failed upload too;
- the first failure is a `gl-broken` row (who "video") in follow.log. It was silent, and the rest of the run was on the CPU.

Test: test_video_gl.py. Its pictures need a GL context (`QT_QPA_PLATFORM=wayland`, no window opens); in the sealed run
only the last three checks are made.
