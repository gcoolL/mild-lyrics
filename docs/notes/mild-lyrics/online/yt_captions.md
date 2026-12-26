# `mild-lyrics/online/yt_captions.py`

## 2026-10-22 — lyrics on a YouTube video's clock, from its captions

Goal: time YouTube videos' lyrics from the subtitles YouTube provides. Decided: re-time the lyrics, don't show the captions as lyrics; and use uploaded subtitles and automatic captions both.

**What YouTube has.** Measured on six videos with yt-dlp:
- Official music videos usually have uploaded subtitles (one per line, timed by a person, about 0.2s early, with ♪ and "(somber music)"), automatic captions (speech recognition, json3 with `tOffsetMs` per word, cut into chunks that cross lyric lines), or both.
- Fan uploads and the YouTube Music tracks normal streaming picks mostly have neither (3 of 4 checked).

So this mostly helps videos played from the YouTube tab or a pasted link. Those are the ones whose cut (intro, skit, edit) differs from the album timing every lyric source has. Dreamflasher's automatic captions show the recogniser filling gaps with "Heat. Heat." and "[Music]". Only real phrases ("complete destruction by shadow") match lyric words.

**The design.** A video's audio is the album recording with things added or cut. So the captions do not supply the timing; they say where each stretch of the song sits in the video.
- Pairs of words (the lyric word and the next one) that also appear in the captions become anchors (album time, video time).
- `_chain` picks the best in-order chain and pays `JUMP` for every change of shift over `TOL`. Plain left-to-right matching pairs the first lyric chorus with the second sung one when the recogniser missed the first (a 20s error, in the made-up test).
- `stretches` splits the chain where the shift changes. It drops stretches with too little behind them (`MIN_WEIGHT`: a caption word counts 1, a subtitle line's first word 2) and merges neighbours within `TOL/2`.
- `retime` moves each line, its words and background vocals with it, by its stretch's shift. A line outside every stretch takes the nearest one. The words keep the source's own timing, so a word sync stays a word sync.
- When every stretch is under `SHIFT_MIN` (0.5s), nothing is moved, since subtitles' habitual lead is not a cut.
- Unsynced lyrics are left alone.

Only real times anchor. For a line-synced source (LRCLIB), a line's later words have no time of their own. They help the matching but never become anchors: an even spread over the line was a guess, and it pulled a made-up 0s shift to -0.6s.

**Where it runs.**
- The resolver's own `extract_info` already lists the caption tracks. `_audio` saves their json3 links in `YC.LINKS`, so no extra YouTube call is made.
- A stream link kept from before asks yt-dlp once (`_asked`). Captions, or the fact a video has none, are kept for a week in `~/.cache/mild-lyrics/youtube-captions/<id>.json`.
- `links_of` takes the uploaded track in the video's own language (else English) and the recogniser's `-orig` track, never a machine translation.
- `LocalPlayer.reading()` puts the upload's id in `meta["yt"]`.
- `LyricsView.on_fetched` (and the held-back `vet_body` answer) shows the lyrics as they come. `yt_retime` then works on a thread, and `on_yt_ready` swaps the moved copy in, only while the same song and the same lyrics are on screen.
- The moved copy is never written to the song's record, so the same song on Spotify keeps the album clock.

**Measured.** Fixtures in tests/fixtures/yt_captions:

| Video | Captions | Shift |
|---|---|---|
| Superhero (Metro Boomin & Future) | uploaded | +40.9s (first line 1.54 → 42.44; subtitle 42.57) |
| Shape of You | both | +6.3s, +7.4s from the album's 3:10 ("The club" heard 16.00 against LRCLIB 9.65) |
| Dreamflasher (Jane Remover) | automatic | +2.2s ("complete" heard 56.24 against LRCLIB 54.03) |

On the real window offscreen (scratch config and cache, no network), Superhero's lines showed on the video's clock with one more row (the interlude for the 42s intro), and without a video id they stayed as they were.

Not done: a video whose lyrics only come unsynced (Genius) gets nothing, though its uploaded subtitles could line-time it.

Tests: tests/test_yt_captions.py (14).

## 2026-11-23: by sound first, for an upload of another length

This Is America's video (`VYOjWnS4cMY`, 245.0s) played in Mild Lyrics with lyrics on the 225.8s album clock. It has no captions in hand, so nothing moved them. A typed offset of 4.15s fixed the intro but not the silence in the middle.

Now, when Mild Lyrics plays a chosen upload whose length is off Apple's `card_ms` by more than `DURATION_SLACK`, `yt_retime` resolves the album cut by name and Apple's length. That is one prefetch-lane ask, waited for up to `RELEASE_WAIT`. Then `MV.audio_map` finds the upload's sound in it, and `YC.shifted` moves each line by its stretch. The upload's own sound is the heard file or its playing link, so it needs no lookup of its own. The map is kept in `youtube-captions/<vid>.audio.json` under the album length. Captions are the fallback.

Measured on that video: album 0–160.6s at +4.14s (intro), 160.8–223.7s at +19.98s (a 15.8s silence).

Hand offsets on moved lyrics are kept under `#<upload>~moved`. One typed against the unmoved lyrics would otherwise be added on top of the map.

## 2026-12-08 — a video's subtitles as the lyrics, word by word

Setting: Player ▸ YouTube subtitles (`yt_subs`, `--yt-subs`, on by default). A YouTube video with no lyrics shows its own subtitles instead.

**Which videos.**
- Mild Lyrics' own player: the upload it plays (`meta["upload"]`, else `meta["yt"]`), once the lyric walk comes back empty.
- A browser (Any media player): `watchable()` in lyrics_gui — a YouTube address when the player gives one (MPRIS), else any browser (Windows and macOS sessions give no address). The id comes from the address, or from `find_video`: one `ytsearch6` on title + channel, taking a result whose title is ≥0.85 alike and whose length (±3s) or channel matches. Kept per session in `_FOUND`.
- Something that is not a song (longer than Longest song, say) used to be dropped by `SessionTransport._worth`. With `subs_videos` it is now held like an unvetted song (`pending["video"]`), and `vet_pending` asks only for its subtitles. Found, it is let through (`allow`) with them as `vet_body`, the same way a lyric answer lets a held song through.
- A held song whose lyric walk misses also gets a subtitle ask (`vet_answer`).

**The document.** `subtitles_doc` builds a `Syllable` document (`_source: "youtube"`):
- Uploaded subtitles first (a person typed them). Each word takes the time of the same word the recogniser heard in that stretch (`difflib` over `tokens`); words between are spread by letters. Last word runs to the subtitle's end.
- No uploaded track: the automatic captions alone, each word timed by its own `tOffsetMs`. Chunks split at a 1.5s pause; a chunk of one or two words just after a short line joins it.
- Cues cached in `youtube-captions/<id>.subs.json` for a week (`subtitle_cues`); links come from `LINKS`, or from `video_links` (the music video's `MV.stream` lookup, so shared).

Real lyrics win: `on_subs_ready` never replaces lyrics already up, and a later lyric answer replaces subtitles. `yt_retime` skips subtitle documents.

Measured: Never Gonna Give You Up (`dQw4w9WgXcQ`) found by title/channel/length, 60 lines from the uploaded track, words timed from the automatic captions.

## 2026-12-13: subtitles found while held were lost

Seen in follow.log: a Firefox video (`7mytXbDeNFk`) had two held tids; both got subtitles at 16:25:03–04. Each `on_subs_ready` set the single `vet_body` slot, so the second overwrote the first. When the first tid came on screen, `vet_body` did not match, the lyric walk missed, and `want_subs` returned early because `_subs_asked[tid]` was already `inf`. Result: no subtitles, and no further ask.

Fix (lyrics_gui.py, backup `.before-1213subskeep`): `_subs_docs` keeps the last 16 found documents by tid. `want_subs` shows a kept one instead of returning, and the tid-change step shows a kept one when `vet_body` belongs to another tid. Shared code: send to Windows.
