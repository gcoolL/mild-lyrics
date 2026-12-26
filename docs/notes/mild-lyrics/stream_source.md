# `mild-lyrics/stream_source.py`

## 2026-12-21: the YouTube tab finds videos that are not music

"FIRST CHESS UPDATE IN 2000 YEARS" did not find GothamChess's video (`hO22ksNdfmg`, YouTube's first result). Two causes:

- `yt_search` left out everything past 20 minutes; the video is 25:10. That limit now holds only when the short results include music (`music_upload`: the ♪ artist badge, a Topic or VEVO channel, or a title saying music video, official audio or lyrics). With none, the rows are YouTube's results as they stand, in its order. Channels and live streams have no length and stay out. Checked live: "nf the search" and "femtanyl" keep the limit; the chess search and "lofi mix" do not.
- The search page said "Nothing found" for every tab when the catalogue had no match, before the YouTube tab was drawn. The tab now comes first.

The tab is reachable for any text now, so YouTube is asked from `run_search` (typing stopped), not at each letter. A failed ask says so and waits `FAIL_WAIT`; before, each repaint asked again. The arrows and Enter act on the tab's own rows. `heard_store.keep` skips an upload that would take over a quarter of the cap: a day-long mix is about 1.4 GB.

## 2026-12-18 — lyrics channels' uploads in YouTube Music's radio

Autoplay played "Shawn Mendes" by "Fall In Luv". Thunder's radio (`RDAMVM9ssQKlLxBdQ`) had served `mGqDd9JgGCM`, "Treat You Better - Shawn Mendes (Lyrics & Vietsub)", in place of the Art Track. That upload comes from a Vietnamese lyrics channel, yet YouTube Music tags it `MUSIC_VIDEO_TYPE_OMV` and links the channel as the row's artist. `yt_radio` handled it as an official video. The cleaner read the title as "Artist - Song", and the byline (the channel) was kept as the artist even though the title named another one. The resolver then searched "Shawn Mendes Fall In Luv" and accepted the lyrics video itself, which has the channel's name on it. A second fetch of the same radio a minute later had the Art Track instead, so the list changes between requests.

An official-video row whose byline artist is not credited in the cleaned title is now treated as someone else's upload. The artist is the title half that the radio's own Art Tracks credit by link (`known`), whichever side of the dash it is on. When neither half is credited there, the row is left out: lyrics channels write both "Song - Artist" and "Artist - Song", so the title alone cannot settle the order. A lyrics channel's upload with no dash in its title still gets the channel as its artist, as before.

Lyric videos are also no longer used as audio. Until now `NOT_RECORDING` let "lyrics" uploads through because they carry the studio track. It now refuses them, using the words `music_video.NOT_IT` uses for lyric videos, plus CJK marks (`LYRIC_MARKS`) matched without word breaks. As before, a word in the song's own title is allowed. `PICK_V` 10 makes saved picks search again on their next play. An upload picked by hand (a pasted link or a chosen result) still plays as picked. A song whose only uploads are lyric videos no longer resolves.

## 2026-11-02 — the playing song's Spotify id, and songs Deezer's search misses

Loca's Spotify id reached the player 36s after its stream resolved, so its first lyric walk ran without Spicy. Asked on its own, the chain finds the id in 4.7s (MusicBrainz). It was waiting in `_sp` (4 workers) behind eight prefetch lookups still running from the batch resolved a minute earlier. `look_spotify(now=True)` now uses `_sp_now`, one worker, and takes a queued prefetch lookup for the same song out of `_sp`. The urgent resolve, the kept-link start and a just-identified file pass it.

"Lost - AL3JANDRO" led with Loca. Deezer's index lacks Lost (on Bury Me with My Gold): even `artist:"AL3JANDRO" track:"Lost"` comes back empty, and the artist's top list stops at 5. `_catalogue_song` reads it off the artist's releases, at most `CATALOGUE_RELEASES` (30). It runs only when the query is a hit's artist plus words that none of that artist's hits are titled. An exact title is preferred over a tagged version, and then the most played. Words that name one of that artist's albums among the hits skip it too (2026-11-08): a pasted album's lookup ("Radiohead OK Computer") had made 31 Deezer requests through it.

## Lift — 2026-10-25

Docstrings shortened in `mild-lyrics/stream_source.py` on 2026-10-25. The full text of each is kept here under its function's name; the line numbers are that day's, after the shortening.

### `spotify_id`

**line 946** — from the docstring, `def spotify_id(title: str, artist: str, album: str = "", ms: float = 0, page=None,`

> A Spotify track id for a song known by name, asked of each source in turn; whatever
> one names is checked against Spotify's public page (version, length) before it is taken.
>
> The song's own ISRC first where it has one (spotify_by_isrc). Then Spotify's own
> search while it is open (`page`); its Web API on the kept token (ISRC first); ListenBrainz; MusicBrainz by name, then by Apple's ISRC; the artist's public
> Spotify page; Genius.
>
> `trouble` is told every step that could not be asked (refused, timed out): an
> empty answer with trouble is "not known yet", not "not on Spotify".

## Hand picks stay with their item — 2026-10-26

A pasted music video (Superhero, 41s of intro, 188.6s against the release's 182s) went on
playing whenever the song was replayed by name. The play log kept the video's length, a
replay built from that row (`home_pages._row_of`) carried 188600ms, which made the same
streams key and passed the length check against the kept pick.

Now: a pick that was the item's own `yt` is kept with `hand`, and an item without a `yt`
searches past it. Items known by name only (no Spotify id, ISRC, yt or uri) are measured
against Apple's length for the song (`card_ms`), not their own, so older picks without the
mark are caught too. The tid of such a song is a name hash, shared by every cut, so a hand
offset typed for the wrong cut has to be cleared once the right one plays.

## A music video's "With <guest>" — 2026-10-27

Autoplay's radio gives an official video as the song it is of, with no id or length. "Tacones
Rojos With John Legend (Official Video)" became "Tacones Rojos With John Legend", which no
Art Track is called (YouTube Music has "Tacones Rojos" by "Sebastián Yatra & John Legend"),
so `release_of` found nothing. With no length to check, `local_align.find` then took the
biggest upload of the name: the solo Spanish original's video, played under the remix's
bilingual lyrics.

`release_of` now reads "<song> with <name>" as the release `<song>` crediting `<name>`, only
when that row credits them ("Stay With Me" is untouched), and ranks copies crediting someone
not asked for after the others, so plain "Tacones Rojos" keeps the solo one. The window's
video length for such a row comes from its resolved upload, not the last song's.

## 2026-10-30 — artist page top tracks on another album

`artist_page_spotify` took the first top track with the song's name and
length. For SAWTOWNE's M@GICAL CURE! LOVE SHOT! that was the copy on the 2026
album CHECKPOiNT!, not the 2024 single the song's catalogue names (and the one
Spicy Lyrics holds a community sync for). With an album given, a top track
whose `albumOfTrack` is named differently is now kept as the fallback; the
releases named like the song's album or title are scanned first, and the scan
stops at the first release not so named.

## 2026-10-31 — skip storms queued the landed song behind the skipped ones

follow.log 23:02:13–15: 13 skips in ~2s, the song landed on took ~45s to load
while its video was shown in 4s. Every skip that found no kept link called
`Resolver.want(now=True)`, and the "now" lane is a two-worker FIFO pool: the
landed song sat behind every song skipped past, each a YouTube Music search
plus a yt-dlp extraction. The video side has its own pick cache and threads,
so it was never in that line.

Now `want(now=True)` marks the song as `_current` and cancels urgent jobs that
have not started (`_drop_passed`); a running one checks `_passed` after Apple,
after the search and before each further upload, and stops (`_Passed`, no
`ready`). A link already found when the check comes is kept. The Spotify grace
is no longer waited for on a failed or skipped-past resolve.

Each resolve now writes a `resolve` row: `took`, `now`, `ok`, and seconds from
its start as each step ended (`apple`, `search`, `tryN`, `audio`, `spotify`),
`passed` when it stopped. Slow single loads (no skipping) can be read off these
rows next time; this change only removes the queueing.

## 2026-10-31 — heard lengths drifted High Hopes onto a slowed copy

plays.jsonl had High Hopes (Spotify 190.9s) at len 190.9, 190.0, 210.7, then
243.0, and the last pick was a 243s SoundCloud reupload, slowed. Play-log rows
(`_row_of`) and the playing song as an item (`np_item`) take their length from
the upload that played, but carry the Spotify uri, so `_resolve` took that
length as the catalogue's: the YouTube Music release (190s) was refused on
length and `local_align.find` returned the upload that fitted. Each play then
logged the new length, and the next search drifted from there.

Those items now carry `heard: True` (kept by `stream_of`), and `_resolve`
treats them like a song known by name: Apple's card length is searched. A kept
pick for the drifted key is retried, refused on length and searched again.
Queue items saved before this have no flag and keep their length.
Queues saved before the flag are marked on restore (`LocalPlayer._heard_before_mark`):
YouTube art, `card_ms` present and more than DURATION_SLACK off `ms`. On the saved queue
that day it marked High Hopes and Hymn for the Weekend (245.8s against Apple's 258.8s,
which had played a BBC Radio 1 live upload, 243s, found by the fallback search) and
nothing else.

## 2026-11-01 — Apple's length beside the asked one

ZEZE failed on every resolve after a restart (12 in a row, ~7.5s each): its queue item had
Spotify art, no `card_ms` and a heard 219.9s (the release is 228s), so neither `heard` nor
the restore mark caught it, and YouTube Music's release was refused on length. Heard
lengths reach the queue by more ways than can be marked, so `_resolve` now asks with
Apple's card length too whenever it is more than DURATION_SLACK off the asked one
(`alt_len`): `release_of(..., also=)` keeps a release at either length, ranking one at the
asked length first; an upload at either length is accepted; and a saved pick is not reused
while the two disagree, so a pick made at a heard length (the BBC live Hymn for the
Weekend) is searched past. Live check: ZEZE at 219.9 finds no release, with Apple's 228.8
beside it finds ghiSpmZu6tk, the one played before.

## 2026-11-01 — live uploads refused by title; every pick made again once

Just Pretend played "Bad Omens | Just Pretend | Live From Germany" (4pmM5zNIiUQ). The pick
was made at 00:38:54 by a build without `alt_len`; the app restarted at 00:39:37 and played
the kept link from stream-urls.json, which no rule looks at again. Two changes:

- `PICK_V` 5: every saved pick (and its kept link) is made again once under the current rules.
- The fallback search refuses uploads that are not the recording by title (`NOT_RECORDING`,
  `not_recording(title)`, passed to `local_align.find(refuse=)` and used on the two
  yt-dlp searches): live/festival/session/BBC/acoustic/remix/slowed and the like. Unlike
  the music video's NOT_IT, "audio" and "lyrics" uploads stay, and a word the song's own
  title has is allowed (Live Forever). `ALT_VERSION` there only ranked these last, and
  "Radio 1's Big Weekend" matched nothing.

## 2026-11-02 — guest versions of one song kept apart

Imagine Dragons' Take Me to the Beach has a solo cut (LOOM) and singles with Ado, Baker Boy,
Jungeli and Ernia, all titled alike. The solo played Ernia's single. Four causes:

- Deezer's search rows carry no contributors, so the versions showed as identical rows.
  `_guests_of_twins` re-reads each same-title, same-lead hit (`TWIN_READS` at most) for its
  credits, only when a search has such twins. The Songs tab now fills its Album column.
- `Resolver.key` ran the title through `norm()`, which drops "(feat. X)", so the Ernia cut
  saved its pick under the solo's key. Guests named in the title now go into the key;
  titles without one keep the key they had.
- That entry's Apple card ("(feat. Ernia)") predates the guest rules and `_named` only
  refused the other way round. A kept card crediting a guest the asked song lacks
  (`_stray_guest`) is asked of Apple once more; if the fresh card's guests differ, the
  entry (upload, Spotify id) is resolved again, else the card is kept and marked `gv`.
  295 of 3648 entries are asked again; most keep their pick (Payphone, All The Stars).
- `release_of` judged guests by the artist field only. YouTube Music puts them in the
  title ("(feat. Ado)"), so every single looked alike and the album name picked Ernia's.
  Title credits now count on both sides, a missing asked guest ranks just below an extra
  one, and when no row credits the asked guests a second search names them (the Jungeli
  single was not on the first page).
- `PICK_V` was raised to 6 and put back to 5 the same evening: re-picking every saved upload
  sent a burst of YouTube asks as the queue prefetched, and at 20:51-21:05 every freshly
  issued link (any video, IPv4 and IPv6) answered 403 while older links still played.
  Whether the burst caused it is not known; the `known()` check below covers the bad entry.
- `_apple_meta` asks by `src_title`/`src_artist`. A queue item carries the last card merged
  into its title, so the LOOM solo's item read "(feat. Ernia)", Apple was asked for Ernia,
  answered Ernia, and the re-ask found nothing amiss and marked it. The mark is `gv` 2;
  marks given before this are checked again. The solo entry's Spotify id was Ado's single.
- `known()` refuses a kept link whose entry fails `_stray_guest`. The check sat in
  `_resolve` only, and the kept link plays without it: the solo had been re-saved at v6
  with Ernia's link, so no resolve row was ever logged for it.

## 2026-11-03 — new links refused for their first ~1.6s; faster lookups

- A link straight out of `_audio` (c=TVHTML5, yt-dlp 2026.10.26) answers 403 until 1.4-2.1s after
  it is made (two probes at 0.25s steps), then 206. The relay passed the 403 to Qt ("Could not
  open file"), `_error` asked for a new link, which was refused alike: three retries, then
  `failed`. Every song not resolved ahead hit it (4 `local-error` rows per cold start on 11-02).
  This is also the 20:51 "every freshly issued link answered 403" above: not the burst.
- `expire=` is the moment the link was made plus 6h (matched against resolve rows), so
  `stream_relay.age()` reads a link's age from it. `open_new` waits out a 403 on a link under
  10s old for up to 6s (`relay-wait` row; one link was refused until 4.3s after it was made); the video Store's `_get` uses it too (its first
  fetch of each new video 403'd and slept 10s). Qt waits for a slow first answer (4s checked).
- Lookup time, one verbose run: webpage 0.75s, two player API calls 0.3s, player script
  0.5-1.1s, deno challenge 0.85s, HLS m3u8 1.1s. Audio lookups now skip hls/dash manifests
  (the m4a https file is still picked) and keep one YoutubeDL per worker thread, whose
  extractor keeps the player script: 3.2s → 2.0s on a thread's second lookup.
- deno is CPU-bound: with several resolves at once (fast skips widen the look-ahead) beside
  another heavy process, the challenge took up to 9.8s and resolve rows read 10-17s.
- Qt asks with `Range: bytes=0-`; googlevideo paces a request with no Range to ~33KB/s, so
  that does not apply to playback.

### Heard songs kept on disk (`heard_store.py`)

- plays.jsonl 10-18..11-03: 1815 streamed plays, 1153 songs; 36% of plays (45% in the last week)
  were songs heard before. Those now start from a file with no lookup.
- A song playing from a link past 20s is saved whole (`save_stream`, `bytes=0-`, ~0.3s for 3MB)
  into `home/heard/` by its YouTube id; `index.json` keeps length, size, last played. Over the
  cap (Home ▸ Keep heard songs, off/1/2/5/10 GB, 2 GB default) the least recently played go.
- `Resolver.pick_of` gives the upload `_resolve` would keep with no search: none for picks
  under PICK_V, hand picks, a stray guest's cut. A file whose length is off both the queue's and
  Apple's (DURATION_SLACK) is not played, so a song whose length moved is picked again.
- The queue's look-ahead skips the lookup for kept songs (Spotify id only). A kept file that
  will not open is dropped and a link fetched, as for a stale link.
- End to end (silent QMediaPlayer, scratch cache): first play 5.8s from Play, replay 0.35s.

### Seeks before the song has loaded

- A seek while the song was looked up (or its link not yet served) went to an empty player and
  was lost: sought to 60s during the lookup, it started at 0.6s. `_do` now holds it as
  `_resume_at`, which `_status` spends on LoadedMedia (as after a stream error): started at 60.0.
- Seeks once loaded were never slow: 776 in follow.log landed in median 0.12s, max 0.57s, and
  the same from a link and a file (Qt ~0.05s to land).

## Explicit Spotify pressing for streamed songs (2026-11-03)

The audio pick already ranks YouTube Music's explicit badge first unless Deezer marks the track clean, but the Spotify id found for the same song was whichever pressing a lookup step named first. FE!N resolved to the UTOPIA clean edit (`3KEMjT3QVfKIl4E9DIcrmF`, contentRating NONE, Spicy text with 19 masked words) while the explicit cut played; the explicit pressing is `42VsgItocQwOQC3XWZ8JNA`. The masked-document swap in `LS.from_spicy` never ran, because the window asks Spicy with the id directly.

`look_spotify` now takes `LS.explicit_twin(sid)` when the item is not `clean` and its title has no `CLEAN_MARK`. `SP_V` 3 → 4 re-checks every kept id once. `keep_for_lyrics` moves the name-key entries that held the clean id along with it. Tests: test_spotify_id "the explicit pressing" checks; `LS.explicit_twin` is stubbed there so the suite stays off the network and the real twin cache.

The first fix did not reach FE!N. The song was in the Spotify library as the clean pressing, and a queue item carrying its own id was never looked up (`spotify_of` returns it). `look_spotify` now hands such items to `explicit_of`. It checks the own id once with `LS.explicit_twin` (skipped where `wants_clean`) and keeps the answer per id in `saved["x"]` ("" = no twin). `spotify_of` reads `x` first. `found_spotify` reloads a playing song's lyrics; local_player lets the new id through, because a library id is not a name key in `spotify_id_known`. Dry run on a copy of the real streams.json with the real queue item: before, 3KEMj…; after, 42Vsg….

## Spotify ids from Spicy Lyrics' track search (2026-11-05)

The id chain (Spotify's page and Web API, ListenBrainz, MusicBrainz by name and by ISRC, the artist page, Genius, then the compilation pass) is gone. `spotify_id` is now one `GET /v1/tracks/search` through `LS.spicy_track_id`. The chain took 3.5s median and 5.2s p90 over 322 resolves in follow.log. The search takes 0.25s median and 0.32s p90 over 51 songs.

- Only a first result of tier `exact` is taken. Among the other `exact` results, one at the same cut (within `SPICY_SAME_CUT`, 2s) is preferred when it is explicit, or when it is clean and the song `wants_clean`. Variants carry no explicit flag.
- `spotify_id_of` sends only the catalogue's own `src_album`. Apple's album can be a compilation's, and `album` picks which release comes back: Empire Ants with "Cupid's Playlist" came back as the compilation's copy, which has no community sync. With no album it came back as Plastic Beach, which has one.
- A song coming up asks with `look_ahead`. That is refused while fewer than `SPICY_RESERVE` (10) requests are left in the window, so lyrics keep their share; the key allows 30 per ~30s per IP. A refusal is `trouble` and is asked again after `SP_RETRY`. A failed search is remembered for `SPICY_FAIL_WAIT` and never retried at once.
- `SP_V` 6: a kept id from the old chain is searched once unless its held Spicy doc is a community sync, and the find replaces it (`sp_was`). beamer boy had been kept as `4nja3Ec7…`, a duplicate CALIFORNIA GIRLS EP copy that the search does not list and that has only Apple's line sync. The search's `exact` pick, `1Rt5f1Ck…` (the single), and the EP copy listed under it both have the community syllable sync. Kept ids with a community sync are never searched again, and misses are searched again as they come up. An id kept before v4 that the search leaves in place still gets its `explicit_twin` check.
- The pasted-link swap (`pasted_links.on_spotify`) and the window's id for other players (`Fetcher._spotify_id`) use the same search. The latter no longer needs the Spotify lookup setting, since no account is used.
- ISRC ids are not sent to `/v1/lyrics`: that lost the community sync on 3 of 11 songs.

Measured on 51 real songs (39 with held Spicy docs, 12 without an id). 25 of 39 got the same id. 14 got another release, and its lyrics had the same source and type in 12 of those 14. One was better (Never Go Down: line → syllable), and one lost its sync (DARE, below). Of the 12 without an id, 10 were found and 8 of those have lyrics (5 community). The two not found were a Japanese-titled song and Adele's Hello at the music video's length (`version`).

DARE: Demon Days comes in two pressings, 244.999s (the community sync) and 244.306s (Apple's length, which is what is sent). The search rightly puts the 244.306 one first and lists the other under it. `spicy_swap` now finds twins the same way: `LS.spicy_twins` reads how the search groups releases, nearest length first within `TWIN_SLACK` (1s), from a search made this run or one asked by name as a look-ahead. It tries at most `TWIN_TRIES` (2) of them and keeps the result a week under `s:` keys in spicy-twins.json. `most_played_twin`, which scraped the artist page, is gone. Live: DARE now gets the community syllable sync from `4Hff…` in 0.77s (3 requests: search, own lyrics, twin lyrics). One caveat: that sync's first line is at 1.04s, while Apple's sync for the 244.306 pressing starts at 0.28s, and the two lengths differ by 0.69s. If the extra length is lead-in, the carried sync runs about 0.7s late on that cut. The heard-offset measurement corrects that for the program's own player (see heard_lyric_offset); a Spotify-played 2WEe keeps it uncorrected.

Tests: test_spotify_id (rewritten for the search), test_spicy_search (replaces test_isrc_match), test_pasted_links' swap section.

## 2026-11-08 SoundCloud links through the relay

SoundCloud picks played as "Could not open file" ×4. Two causes:
- `stream_relay.open_new` logged `relay-wait` with `round(age, 2)`, but `age` is None for any link
  that isn't googlevideo; an open slower than 0.1s raised TypeError and the relay answered 502.
  This came in with the 11-03 young-link 403 wait.
- SoundCloud's audio is fMP4 HLS signed by CloudFront: the playlist's Policy has `DateLessThan` about
  5 min after the link is made, and its segments about 2 h (the `expires=` query field). `_audio` gave the link a 1 h
  life, so a link resolved ahead was handed out dead. `_policy_end` reads the Policy now, and
  `known()` needs only 30 s of life on such a link (enough to open the playlist), not 300 s.
A YouTube bot block no longer stops SoundCloud links from resolving.

## 2026-11-28 — uploads picked by name, not length alone

STARSET's unreleased songs (r e v e l a t 1 0 n s) were played as whatever
fitted their length: "e n 1 g m a" as SoundCloud's "eggman", "p a p e r m a c h e"
as "a-e-r-o-p-o-r-t", "a l w a y s y 0 u" as another STARSET song. Two faults:

- `norm()` emptied names that are all brackets: "[aether]", "[hex]" and every
  other interlude were one key, `|starset|41`, and one search for "STARSET".
  Such a name now keeps its bracketed words.
- `local_align.find` asked only the by-plays hits and Topic releases to name the
  song; SoundCloud and plain YouTube hits passed on length. The audio search
  now passes `named=True`: every hit's full title must contain the song's name,
  and its uploader or title the artist's (samuw020's own "Aether" fitted
  [aether]'s length). The fallback searches in `_candidates` follow the same
  rule. The editor's search keeps length-only, where the user picks.

A title in a script `GR.key` drops (kana, hangul) has no key, so it is still
picked by length. `PICK_V` 8 picks every saved upload again once, with its
cached link. Offline test: tests/test_named_pick.py.

## 2026-11-28 — same-named twins told apart by a guest (`twin_cut`)

Enemy has two 173s releases on YouTube Music named alike, `vxa8ShIm9yw` (solo,
USUM72120989) and `IOrbP1OqNsg` (with JID, USUM72119916), and both rows credit
JID, so no title or credit rule could separate them. A queue row carried the
solo upload under JID's card: JID's video and JID's lyrics over the solo bridge.
Told apart by sound (the two differ only at 1:45–2:15) and by ISRC.

`twin_cut` reads Deezer's twins (same name, lead, length to 2s) whole, takes the
names that alone set two of them apart (Riot's re-issue credits JID without
Arcane/League of Legends: that pair is noise), and plays the twin whose credits
match the ask, through `isrc_release` (YouTube Music's ISRC search finds each
cut exactly). Applied:

- in `_candidates` when the release search keeps more than one row, both ways:
  a solo ask gets the solo, a guest ask the guest's cut;
- to an upload a row carried, only toward a guest the ask names, never away;
  pasted links (`video` set) are left as pasted, so either cut stays playable
  by its link;
- to kept picks once each, on look-ahead resolves only (no delay at start).

The answer is kept as `twin: {of, to, v}` per song key; `pick_of`/`yt_of` follow
it, since the queue keeps the carried upload. `TWIN_V` re-checks them all.

## The app's own yt-dlp (2026-11-28)

Just Like Fire's YouTube Music release (iM_kZ930uic) played in a browser, but the installed
yt-dlp 2026.10.26 said "This video is not available": its JavaScript challenge solver failed
on YouTube's new player (b485e332). 2026.11.23 played it. Users can't be expected to update a
system package, so `ytdlp_fresh.py` keeps a copy under the cache (`yt-dlp/<version>/`):
yt-dlp's pure wheel plus the yt-dlp-ejs version it pins, checked against PyPI's sha256. It
looks every 12h when update checks are on. The copy goes on `sys.path` at start only when it
is newer than the installed one; `local_align.ytdlp()` gives child processes the same copy.
It still needs a JavaScript runtime (deno, node, bun) on the machine for the challenges.

When every release candidate fails, the resolver goes on to the wider search. That pick is
saved as `spare`: the release is tried first again on every resolve, so a fixed yt-dlp moves
the song back to the official upload.

Checked on a Windows laptop with no deno, node or bun (yt-dlp 2026.10.21): the old setup said
"not available"; the app fetched yt-dlp 2026.11.23 (2.6s) and deno 2.9.8 (7.2s), and the song
played with deno solving the challenges. The new yt-dlp also played it with every runtime turned
off, using the player clients that need no JavaScript. So for this song the yt-dlp version was the
fix, and deno covers the uploads those clients can't play.

## 2026-12-03: busy upstream, one retry in the relay

A line click seeked a stream that hadn't been kept yet (its keep had timed out). googlevideo cut
the body at 1.8 MB, and the relay's resume got a 503 about 8 s later. That surfaced as "Demuxing failed".
The next three fresh links all failed with "Could not open file", and the player gave up. A
fresh link fetched outside the app ~25 s later served the same range fine (206 ×2). So this was a
short busy spell upstream, not the bot check.

`stream_relay._open_again` now tries an open or resume once more after BUSY_WAIT (2 s), but only on
a 5xx or a failed connection. It doesn't retry a 403 (stale link: the player fetches anew) or a
timeout (the open already waited 20 s). Rows: `relay-retry` (what, range, err) and
`relay-open-failed` (range, err). Before this, open failures went unlogged, so "Could not open
file" could not be traced back to an upstream status. Test: tests/test_stream_relay.py.

## 2026-12-08: look-aheads give way; a song with no copy is not looked up ahead again soon

After ten quick skips the python (yt-dlp search) and deno runs went on for half a minute.
follow.log: nearly every resolve was `now: false` -- local_player's look-ahead, AHEAD songs (3-10,
the longest recent run of quick skips) -- and only an ask to play now gave way on a skip. Songs
with no YouTube Music release took the full search (15-19 s); one with no copy at all ("take
off | merıc") failed after 37 s and was searched in full again 40 s later, failing again.

- `want(ahead=True)` marks a look-ahead; `set_ahead(songs)` (local_player, every time it looks
  ahead: the current song and the next AHEAD) says which songs are coming up. A look-ahead for
  any other song gives way: dropped if not started, else `_passed` stops it at its next step
  and `local_align.find(stop=)` kills its searches. Other asks (the music video's release map)
  are untouched.
- A search that found no copy (`"missing"` in its answer; not a block or an error) is not
  looked up ahead again for `MISS_AGAIN` (30 min); asked to play now, it is still tried.

Checked on Resolver with _resolve stood in (2 s, checking `_passed` as it goes): skipped past
while running -> stopped part way; waiting in line -> never started; songs still coming up
resolved; nothing left in busy/_jobs; a missing song not run again ahead, run again to play.

Same day, later: still "python ×12" at up to 50% CPU after quick skips -- two look-ahead songs
with no length ("american dream | thekevil", "million days", key `|0`) each running the full
search, three yt-dlp runs at once, each run three processes (the venv's python.exe stub, the real
python, a conhost). Now (local_align): a yt-dlp search runs in "Mild Lyrics Search.exe"
(procname "search"), the venv's Python as one windowless process, noconsole.guard() first;
and at most YTDLP_AT_ONCE searches run across all finds, a look-ahead's one at a time
(`_SEARCH_SLOTS`, `_AHEAD_SLOTS`; `find(urgent=)`, passed down from the resolver). Checked from
pythonw: one process per run, no conhost, output through the pipe, errors on stderr as before;
two look-aheads and a song to play: 3 at once at most, look-aheads 1, the song to play done in
2 s beside them; a look-ahead skipped past while waiting for a slot gives up.

## 2026-12-09: which MusicBrainz release a single's cover comes from (`SINGLE_V` 7)

All Girls Are the Same (Juice WRLD) showed a grainy cartoon dog. Apple has no single of that
name, so `single_art` fell through to MusicBrainz and took the earliest release in the single's
group: the 2017-12-22 SoundCloud post (`[no label]`, no barcode, only a SoundCloud link), whose
picture was the upload's. The same group holds the Grade A / Interscope release of 2018-04-13
(barcode, Spotify and Beatport links) with the single's drawn cover.

Of the 1248 songs asked, 160 distinct covers had come from the Cover Art Archive. Looked at
side by side with the album cover, three kinds were wrong:

- uploads ahead of the store release (All Girls Are the Same);
- a photo of the disc filed as the front. The Cover Art Archive types these `Front` + `Medium`
  (Gold Cobra, The Kids Aren't Alright, Reborn);
- vinyl: Before I Forget's two official 7"s are picture discs (its promo CDs have the masks), and
  one Smells Like Teen Spirit 7" is DGC's plain company sleeve. Before this change these were
  avoided only by the order in which MusicBrainz happened to list releases with the same date.

`single_art` now reads each group with `release?release-group=…&inc=labels+media` (still one
request) and goes through the releases by `_release_rank`: sold (a barcode or a real label)
before uploads; CD or download before vinyl, cassette or shellac; official before promo; then
the date, with a bare "1991" sorting after "1991-09-10". It skips images typed `Medium`, and
releases with the status Bootleg or Cancelled. Withdrawn releases still count: all three of We
Are's (Hollywood Undead) are withdrawn, and their cover is the real one. A group whose best
cover is an upload is kept only as a fallback while the later groups are looked through.

MusicBrainz was busy throughout (503s). `_mb` gives up after three tries, and `single_art`
returned `""` for that, which is stored as "this song has no single" until the next bump: four
of the first rerun's empties (My Type, Man of the Year, Lost, Last Friday Night) were only that.
A busy, timed-out or unreachable MusicBrainz or Cover Art Archive now returns `None`, so it is
asked again on the next play. A 4xx other than 429 is still `""`.

Rerun over the 160 under the final rules: 118 covers the same, 2 now none (Gold Cobra and Reborn
have only disc photos, so the album's cover shows), 40 changed. Looked at side by side, 2 of
the 40 were fixes (All Girls Are the Same, The Kids Aren't Alright). Most of the rest are the
same artwork from another release, and a few are another real variant of the single (Bring Me to
Life, Going Under, Treasure). None got worse. The first rerun, before the CD-before-vinyl rank
and the bare-year date, had put the picture disc on Before I Forget and the plain DGC sleeve on
Smells Like Teen Spirit.

Not changed: Lying From You only exists as a promo CD (white text sleeve), and God's Plan, Under
the Influence, Change and Burn It to the Ground are official label releases with that front.

## 2026-12-10: young links refused for up to 12.7 s; the relay waits until a link is 20 s old

Asked: was YouTube rate-limiting us? No. From 15:05 to 15:52, follow.log had 16
`relay-open-failed` 403s. There were no 429s or bot checks, and lookups kept succeeding.
Every cached link probed later (41, both clients) answered 206, including one refused at 15:44.
"Borderline" got three fresh links in 30 s. Each was refused for the whole 6 s `YOUNG_WAIT`,
and then the player gave up ("the stream stopped by itself"). Between 14:30 and 15:00 young
waits were ≤0.8 s and there were no 403s. Around 15:45 a few YouTube Music searches took
38-69 s (0.9 s by 15:57).

How long a fresh link answers 403, timed with yt-dlp 2026.12.6 by probing 2 bytes every 0.25 s:
- c=TVHTML5 (`tv_samsung`): 4.3, 4.5, 4.6, 4.6, 5.2, 12.6, 12.7 s after it was made
  (11-03: 1.4-2.1 s, once 4.3 s). Lookups that returned one took 2.4-6.9 s.
- c=VISIONOS: 206 on the first ask, 0.8-1.4 s after it was made. Lookups asking only visionos
  took 0.8-1.9 s.
yt-dlp's default asks both clients (`_DEFAULT_CLIENTS = ('tv_samsung', 'visionos')`). Of the
stream-urls.json entries made from 15:00 to 15:52, 6 were TVHTML5 and 40 VISIONOS. Which
client's link a failed song had is not known, because its refetch overwrote the entry.

Changed (stream_relay, stream_source):
- `open_new` waits out a 403 until the link is `YOUNG` (20 s) old, not for 6 s from opening.
  The old `YOUNG` 10 s cutoff also skipped the wait for any link handed over after 10 s.
  It asks every 0.25 s for the first 3 s (`YOUNG_SLOW`), then every 0.5 s. A raised 403 carries
  `age` and `tries`, which `relay-open-failed` now logs; `relay-wait` logs `tries` as well.
- `gone=`: the relay passes `_Handler._gone` (the player's socket reads as closed), so a skipped
  song's wait stops at the next ask. The row for it is `relay-left` (range, err, tries, age), and
  a hang-up before the answer goes out is `relay-left` too. Neither is a ConnectionResetError
  traceback in mild-lyrics.log.txt any more.
- `save_stream` (the heard store and the editor's copy) opens through `open_new`.
- `local_player._error` is unchanged. The relay now holds the player's request open on the same
  link, so a refetch only follows a 403 past 20 s.

Checked: ffmpeg run the way `gapless_player._Decode` runs it, and a QMediaPlayer with no output,
both waited out a 20 s first answer from a loopback server (exit 0 at 20.1 s; LoadedMedia at
20.0 s). Fresh TVHTML5 links through the relay: ffmpeg (waited 1.7 s, 5 asks), QMediaPlayer
(waited 2.7 s, LoadedMedia), and save_stream (waited 1.3 s, 2.9 MB). A request whose client
closed 1 s in logged `relay-left` 0.11 s later after 4 asks. On a loopback link that
answers 403 until it is 12.6 s old, handed over at 3 s: the old code returned 403 after 6.2 s and
the new one returned 206 after 10.1 s. On a link that never answers, the new code gives up when
the link is 19.6 s old (40 asks).

Not explained: two links over 20 minutes old were refused at 15:44:19-20 (a keep and a play,
during four skips in 3 s) and served fine 11 minutes later. Old links still get no wait.

Open: putting `visionos` first in `player_client`, with tv_samsung as the fallback, would likely
avoid most waits. Not checked: whether yt-dlp then takes visionos's copy of an itag both
clients offer. Asking visionos alone took 0.8-1.9 s per lookup; tv_samsung alone took 2.4-4.5 s.
Done 2026-12-11, below.

## 2026-12-11: song lookups ask visionos alone first

`_audio` now goes through `_audio_info`. For a YouTube link it asks `AUDIO_FIRST`, which is
`player_client: ["visionos"]` and needs no player script (`REQUIRE_JS_PLAYER: False` in yt-dlp
2026.12.6). It falls back to the default clients (`AUDIO_OPTS`, tv_samsung then visionos) when
that raises or gives no link, and logs an `audio-first-missed` row (url, why) through
stream_relay's log, which is the local player's follow.log. A bot check from visionos ("not a
bot") is raised as it is, because the default clients would get one too; `_audio` takes it to
`MV._blocked` as before (the IPv4 retry goes through `_audio_info` again). Links that aren't
YouTube (SoundCloud and others) go straight to the default. `_audio_ytdl(first)` keeps one
YoutubeDL per kind per thread. `_audio_cli`, music videos and `yt_captions.video_links` are
unchanged.

Why visionos alone and not `["visionos", "tv_samsung"]`: yt-dlp keeps the first client's copy
of an itag (`process_manifest_format`: a (proto, language) already seen for an itag is
skipped), so that order would pick visionos's link, but it still asks both clients and needs
the player script, which is the slow part.

Compared on 27 videos against the default, one lookup each:
- 20 cached songs (art tracks): all 20 ok; same itag 140, duration and filesize; no captions
  either way. Median lookup 0.83 s against 2.58 s. The default's link was c=TVHTML5 every time.
- 7 uploads with captions, from YouTube Music's Videos search plus Ut0zqIXuY6s: the same
  `links_of` result on all 7 (3 automatic, 2 uploaded, 2 none). The automatic captions taken
  from a visionos lookup fetched and read (317 words).
- Fresh visionos links answered 206 at once to bytes=0-1, 0-1048575, 0-, no Range and 1048576-.
  A fresh TVHTML5 link of the same song answered 403 to the first three until past 5 s.

Tests: the branches with stand-ins (no network, MV._blocked stood in, youtube-blocked.json
unchanged) covered a link from visionos (default not asked), an error, no link, a bot check (not
passed to the default), not YouTube, and ImportError (the CLI path). Real `_audio` calls returned
c=VISIONOS, answered 206 in 0.1-0.5 s, and played through the relay in ffmpeg in 0.19-0.34 s
(7 songs).

Not explained: in the first test run, one song through ffmpeg and the relay failed after 18.25 s.
That fits a 403 waited out until the link was 20 s old. The run didn't log the link's client or
the relay's rows, and the same song and six others worked on every try after that.

## 2026-12-16: visionos links refused past their first 1 MB

Reported: no song that was not kept on disk would play. follow.log had `relay-open-failed`
403s after 20 s of asking, a new link, the same again, every ~31 s.

Some c=VISIONOS links serve bytes 0-1048575 and answer 403 to anything past that, so to the
whole-file ask (`bytes=0-`) too. They do not get better (4 asked again 25 s later). IPv4 and IPv6
alike. New sessions: 6 links of 24 refused, some minutes later 0 of 54, while the running app,
on the sessions it keeps per thread (`_audio_ytdl`), had every link refused in the same minutes.
So the refusal seems to go with the yt-dlp session. Default clients (TVHTML5): 0 of 8 refused.

- `stream_relay.refused_past(url)`: a two-byte ask at 1 MB, ~0.06 s. `_audio_info` asks it of each
  visionos link; refused, the thread's session is dropped and a new one asked once
  (`audio-first-refused` row), then the default clients (`audio-first-missed`, "refused past 1 MB").
- `stream_relay.open_new`: a VISIONOS link's first 403 is checked at byte 0. Served there: raised
  at once instead of waited on for 20 s. Other links wait as before.

Tests: tests/test_capped_links.py (no network).

### Later the same day: the check missed capped links

California Love still would not play. `refused_past` asked for 2 bytes at 1048576, which a capped
link still serves (100 KB from there is refused). It now asks for the file's last 2 bytes: on 60
kept links that agreed with the whole-file ask every time (41 served, 19 refused). New sessions are refused too at times
(2 of 4 for this song), so the default clients after them matter.

- Kept links: `Resolver.live` from stream-urls.json drops googlevideo links without `whole`, set
  on every link resolved since the check.
- `stream_relay._serve_kept`: with two readers waiting on a refused link, the first took `err` and
  the other waited 25 s (READ_WAIT) with no download running. It now asks again.

Live, a new session per lookup: 9 links of 35 refused, the check right on all 35. 6 lookups hit a
refusal: 3 got a good link from the second session, 3 from the default clients; all 6 played whole.
So the refusal is not only a long-kept session's, as first thought above.

## 2026-12-17: autoplay's new asks

For autoplay's lists (home_page.md, "2026-12-17: autoplay stays on the song"):

- `yt_radio` also returns `seed` (the song's own YouTube kind: ATV, OMV, UGC), `kids` (rows from
  children's channels, `AP.KIDS`) and `ugc` (other uploads). Children's rows are marked `child`.
  UGC rows are still never returned, and OMV rows only with `clean`.
- `yt_songs(q)` / `YouTube.songs`: YouTube Music's Songs search (Art Tracks), kept a day. `_ytm_items`
  was split out of `_ytm_rows` for it.
- `dz_albums(q)` / `Deezer.albums`: Deezer's album search, kept a day.
- Later the same day: `yt_related(name)` / `YouTube.related` read the artist page's "Fans might also
  like" row (names and browse ids, kept a day). This covers artists Deezer cannot place: ShadyVox has no
  related artists there and its artist radio fails with "no data". `_yt_artist_id` was split out of
  `yt_artist_top`, which now takes a known browse id (`bid`) and then skips the search.

Backup: `stream_source.py.before-1217queue` (from before all of these).

## 2026-12-17: kept cards asked again for their home album (`.before-1217fromalbum`)

Cards in streams.json picked before `LS.from_album` (see lyric_sources.md, same day) kept the
compilation's name and cover. `_named` now returns False, once, for a kept card whose
src_title names a home album that its album is not, and that lacks `fv` (set by `_apple` from
now on). If Apple cannot be reached then, the kept card is used as before.

## 2026-12-18: half-name search hits dropped

Searching "Rocket League" led with League Of Legends' "Burn It All Down": Deezer matched "league" in
that act's name. `_half_name_hits(q, tracks)` (run first in `dz_search`) drops a row when:
- an artist name in it shares only part of the query;
- the query's other words are nowhere in the row (title, album, names);
- those other words are not another act in the results ("kendrick drake": Poetic Justice's Drake guest
  is missing from Deezer's search row);
- at least two other rows have a title or album that starts with the query (the query names a thing).
Checked against 36 live searches: only the LoL row on the three Rocket League searches goes.
Spotify's in-app search (songs set to play in Spotify) is untouched. Test: tests/test_half_name_search.py.
Backup: stream_source.py.before-1218halfname.

## 2026-12-20 — Cover look segfault

Two crashes in one afternoon (SIGSEGV), both on a `_caa_scan` worker in `_look`: `QImage.convertToFormat(Grayscale8)` -> `QColorTransformPrivate::prepare`, right after a corrupt JPEG. A grey conversion runs through Qt's colour transform for an image with a colour space; several scans run on a pool at once. `_look` now drops the colour space, converts to RGB32 (no transform) and takes the luma itself. Checked against 400 cached covers: hashes move by a median of 1 bit (max 12) from the old ones. They are compared only within one search, never stored. 12 threads × 5 passes ran clean.

## 2026-12-22: an artist's capitals

Deezer's artist record says "SLAYR", its song credits "slayr". `as_credited` gives an artist in search and on their page the spelling most of their own songs there use, when only the case differs. Test: test_releases.
(2026-12-24: Apple Music's spelling goes over that in search, see the end of this file.)

## 2026-12-24: a compilation gives way to the song's own album

Apple calls High Voltage's own copies "High Voltage (B-Side Rarities)" and "(Bonus Track)", so the only row with the plain title is on "Sextape: Hot Rock Songs", and that set's name and cover became the song's. 518 of 8,599 kept cards were on another album than the one the song came from; many of those are such sets (Get Lucky on "2010s Hits").

- `LS._apple_card` says `compilation`: a various-artists set that is neither a soundtrack nor the home the title names.
- `Resolver._own_album`, asked only for those: the album the song came from with the cover it came with, else Deezer's row for the recording (not one Deezer calls a compilation, nor a remix's release). Where neither has a cover, the row keeps its own. Where there is nothing else at all, the set stays.
- `set_art` is the cover refused, so a queue row already wearing it changes it (`LocalPlayer._take`).
- Kept cards without `cv` whose album differs from `src_album` are asked again, once: in `_resolve`, or by `mend_card` for a song kept on disk and for a download. The single's cover already found is carried over.
- Downloads (`upload_of`): the cover is the filed album's, as its folder already was (home_page.md, 2026-12-21).
- Files saved before this carry the set's picture. `Identifier._wrong_set` shows the matched album's cover for a file in the downloads folder whose album tag is another album than the match's. An edition, a single named after the song, details set by hand, and files from elsewhere keep their own picture. The files are not rewritten.

`deezer_row` moved here from downloads.py. Tests: test_own_album, test_downloads, test_identify_pick.
## 2026-12-24: past every compilation, wherever a song is shown

Moves Like Jagger showed as "20 #1's: Party Hits". Three faults, none of them that song's own:

- Apple has the long title ("... [Studio Recording From "The Voice" Performance]") on nineteen various-artists sets only. Hands All Over names the same recording (one ISRC) plainly, in the same answer, and `_untagged` keeps only rows titled as asked. `_past_sets` now looks at all of them: the same ISRC first, else the same song at that length with the same guests, on a release that is no compilation and has the artist on it. Where the answer is a page of sets, one more search asks 25 rows by the bare title. A radio edit no album has goes to the album with the long one, last. The card carries `own` (that release's album and cover) and `sets` (every set seen by others; an artist's own Greatest Hits is not one).
- `_own_album` trusted the album the song came from. It may be a set too (a YouTube Music or queue row): one named in `sets` no longer counts. Order: the album it came from with its cover, Apple's `own`, Deezer's row.
- The card was put right only as the song started, and nothing told the rows already made from the old one: the queue, plays, likes, kept files' cards, the song page.

What changed for those rows:

- A card taken off a set keeps `sets` and `set_art`. `Resolver.off_set(row)` gives a row on any of them its song's album and cover, 0.6 us a row. A file (a row with a path) keeps what its tags say; a single's cover stays; no row moves onto an album known as a set.
- `mended` says the sets' names; `Home.off_sets` puts plays, likes, playlists, kept cards and the queue right, and runs once at the start. Plays are changed in memory only, except new ones, written as they are shown. 1.5 ms for one card over 6,800 plays.
- `CARD_V` 2: cards on another album than they came from, and those that came with no album, are asked again once. 828 of 8,828 here. `mend_next` does one every 30 s, newest first, and rests 10 minutes when Apple does not answer; the player's next few go first (`single_due` in `_prefetch_quiet`).
- Two cards may be kept of one song, one of them still on another set. `refuse` leaves that one to `mend_next`; before it did, a kept file went from "20 #1's" to "Tween Party".

Apple's search refuses an address (429, no Retry-After) after about 110 asks in a few seconds, for ten minutes, and the running program with it. Sample slowly.

Tests: test_off_sets, test_own_album.

## 2026-12-24: a typed search in Apple Music's order

"slayr" showed the artist as Top result with Slayyyter's songs beside it. Deezer's search is loose about
spelling and ranks by popularity: three of its first five songs were hers, one was slayr's, and the artist's own
songs were put first (`_own_songs_first`) only from two of the first five on.

`apple_search.py` asks Apple Music's catalogue (`amp-api`, the web player's key, as everything else here does)
beside Deezer's three asks, and `in_apples_order` puts Deezer's rows in its order. Deezer's rows stay what the
page holds: their pages, artists and playback need Deezer's ids.

- Apple's songs are matched by ISRC, else by name, artist and length. What Deezer's search lacks: three or more by
  one artist come from that artist's top 100 (one ask), else the first `FIRST_READ` by code. A row Apple credits a
  guest on that Deezer's search left out is read whole. Albums: Deezer's own hit, the album of a matched song, or
  by UPC. `dz_kept` keeps these reads, as each letter typed finds much the same ones.
- Deezer's other rows follow only if every word typed is in them (`answers`). Once the top result is an artist
  called exactly that, whole words count: "slayr" keeps nobody else, "slay" still finds Slayyyter.
- Top: Apple's `topResults`, the first one Deezer has. An artist typed another way ("tayler swfit", 米津玄師) is the
  top when all the first songs are theirs and none is called what was typed (`_artist_meant`).
- Deezer's answer stands, as before, where only it has what was typed: half a word ("the emptin" is The Emotion to
  Apple), "nastywerk". Genres, labels and `_named_album` decide as they did.
- Apple away: Deezer alone, less what only looks like the words typed (`_those_meant`). Apple is waited for
  `APPLE_WAIT` (3 s) at most, then left alone for `APPLE_REST`. `apple_ask` takes a new key once when the kept one
  is refused.
- Apple's search has a limit too: "too many requests" (429, no Retry-After) for minutes on end, for /search only.
  It is shared with the lyrics lookups, so `apple_ask` then leaves every search of its own for `SEARCH_REST`.
- `_those_meant`: the fallback had put slayr's songs first but left Slayyyter's albums and songs in. Where the artist
  typed sings two of the first five songs or a third of all (`_theirs_mostly`), only what is theirs or holds the
  name in full stays. Otherwise the songs stay as Deezer had them, and an album or artist stays if it is of one of
  the first songs or holds what was typed. The strict rule for every artist called just what was typed was wrong:
  "lin", "hello" and "fire" have a nobody of that name, and lost Linkin Park, Adele and the songs called Fire.
- Background asks (home shelves, autoplay) read nothing by code.
- Top results lists four songs that look different (`Search.unlike`); "clocks coldplay" had the same line four
  times. The Songs tab keeps every release. The arrow keys stop at the last song shown.

Why not the open iTunes endpoint (`itunes.apple.com/search`, free, no key): it is usable, six of its first ten
songs for "slayr" are his, with songs by others among them (crmb!'s SlayR). But its rows carry no ISRC to find
them on Deezer by, there is no top result across songs, artists and albums, and Apple caps it at about 20 asks a
minute. As a second choice its albums are worse than Deezer's filtered ones: mostly other Slayrs' and Angel Slayr's.

45 searches before and after, answers recorded: the top result was wrong or a nobody of that name for 13 of them
(1x1, fukumean, numb, believer, 1999, bad apple, die with a smile, slay, infected, アイドル, 米津玄師, tayler swfit,
kendrick drake; the page itself already passed over an artist who sings none of the songs) and is not now. Asks per
search: 9.2 before, 10.3 now; the most, 45 before, 21 now. Test: test_apple_search.
Who is listened to here is put in front afterwards, by the page: home_page.md, same day.

## 2026-12-24: a kept song plays though its row has another length, or no link is to be had

Bones was on disk and would not play. Its row came with no length, so its key was `bones|imagine dragons|0` while the
copy was kept under `...|41`; the lookup went to YouTube, which was refusing (bot check).

- `Resolver.pick_like`, over `Store.filed` (kept songs by the part of their key before the length, rebuilt when the
  store changes: 0.3 ms for 656 songs): used by `_heard_file` when the song's own key finds nothing. The kept
  copy must be one a search picked under the current rules, with the same title (brackets too: key() drops
  "(Live)") and within `DURATION_SLACK` of the row's length, or of the card's when the row has none. A row a second off
  can also cross the key's 4 s step (Clocks, 76 and 77).
- Not for an upload named by id, a pressing asked for, a clean cut, or while a plugin is still to be asked: as `pick_of`.
- `LocalPlayer._kept_anyway`, when a lookup ends with no link: any kept copy that is the song (`Offline.kept_any`), before
  the error is said or the queue moves on. Its pick may be due again (made under an older rule, or `hand`: it came with an
  autoplay row). The heard length counts, not the card's, so a video kept under the song's name stays out. Logged as
  `local-kept-anyway`.
- `same_guests`: "(feat. Demi Lovato and blackbear)" was read as one name, which holds "blackbear", so the Monsters with
  one guest passed for the one with two. Both are 174 s.

On the play log (3,926 different streamed rows): 156 found their copy by their own key, 58 more do now, and 175 have one
that plays if no link is to be had. Test: test_kept_without_length.

- `stream_source/single_covers.py` `_release_rank`: Which of a single's MusicBrainz releases to take the cover from, best first: one sold in stores (a barcode or a label) before an upload; a CD or download before a record or tape; an official release before a promo; then the earliest, a bare year counting as that year's end. All Girls Are the Same's first release is its 2017 SoundCloud post, which wore a cartoon; the single's own drawing is on the Interscope release four months on. A record's front is often the disc itself: Before I Forget's two official 7"s are picture discs, its promo CDs carry the masks, and Smells Like Teen Spirit's 7" was filed in DGC's plain sleeve (2026-12-09).
- `stream_source/single_covers.py` `_adb_cover`: TheAudioDB's cover for a MusicBrainz release group, looked at as _caa_scan looks, or None. A clean copy more often than a scan, but at times another edition's (In the End's UK CD, with its "Includes previously unreleased material" strip) or a photo of the case (Basket Case's), so _best_scan takes it only as a copy of the picture the releases settled on.
- `stream_source/single_covers.py` `_genius_cover`: Genius' song art, looked at as _caa_scan looks, or None; asked only with the user's Genius access token (the API's, never the site's). Often the single's own cover uploaded clean (Lithium's, 600 px), at times the album's, so like _adb_cover's it is only taken as a copy of the picture the releases settled on.
- `stream_source/single_covers.py` `_best_scan`: The cover a single's releases show, in its best scan. The picture is the one the most official CDs and downloads share (a record's own is often the disc or the label's plain sleeve, a promo's a design of its own), then the one most releases share, then the earliest. Its scan: not tiny, then square (the window crops a cover square), then the sharpest; a record's or a promo's scan is fine once the picture is settled. Smells Like Teen Spirit's CDs say "Compact Disc Maxi-Single" over the picture its UK record shows bare, square and 760 px; In the End's first CD was kept at 244 x 207, which the crop cut "LINKIN PARK" from, and its 1000 px European CD shows the same picture; Basket Case's cartoon is on its UK CD at 416 px and its German 7" square at 600 (the band's photo is on its German CD and US promo) (2026-12-10). The largest `clean` copy of that picture (_adb_cover's, _genius_cover's), square and 500 px or more, is shown over every scan of it: Lithium's sharpest scan prints "Compact Disc Maxi-Single" under the doll, TheAudioDB's 700 px copy is the bare cover (2026-12-11).
- `stream_source/single_covers.py` `single_art`: The cover of the single this song first came out on: Apple's earliest single of that name, or MusicBrainz's where no store still has it (Hope's, folded into "?", 2026-11-29). "" for a song with no single; None when Apple, MusicBrainz or the Cover Art Archive did not answer, so it is asked again next time (a busy MusicBrainz was kept as "no single" for good, 2026-12-09).
- `stream_source/deezer.py` `best_artist`: The artist called `name`: spelt exactly that first, then the best-known of the names that only match without punctuation. Deezer lists "NF!" (48 fans) before NF (661k) for "NF". An exact spelling with no albums of its own gives way to a better-known namesake that has some: Deezer keeps a renamed artist's new spelling as an artist of guest credits alone ("JAŸ-Z", 3.9k fans, 0 albums) beside the real page ("JAY Z", 3.6M fans, 67 albums) (2026-12-10).
- `stream_source/deezer.py` `_named_album`: The album `q` names, by its title alone or with its artist's name, to lead the search. "Hybrid Theory" led with a tribute act called that (74225) and its songs, Linkin Park's album second in the albums row. Not a single, not where a song by someone else has that name ("numb"), and not over an artist spelt exactly as typed who is at least as known (self-titled albums).
- `stream_source/deezer.py` `_half_name_hits`: Rows Deezer matched on part of an artist's name alone, dropped when the whole query names something else. "Rocket League" led with League Of Legends' "Burn It All Down": "league" is in that act's name, "rocket" nowhere in the row, while a dozen other rows are called Rocket League (two rows whose title or album starts with the query are needed). Kept: a name the query holds or that holds the query ("league of leg"), a row with another typed word in it ("rocket league burn"), a row whose missing words are another act ("kendrick drake": Poetic Justice's Drake is not in Deezer's search row), and every row when the query is no one thing ("drake kendrick").
- `stream_source/deezer.py` `_loose_key`: _song_title_key with a styled spelling undone: spaces were already gone, digits standing for letters are read as them, so Starset's "v 0 y a g e r" is voyager and "n0stalg1a" nostalgia. Tried after the plain key across artists ("7 rings" is no one's "t rings"), and alone within one artist's own releases.
- `stream_source/lyric_search.py` `asks_first`: `q` without a word at either end asking for a song's first recording ("original", "og", "first", "1st", "the original version"...), and whether it had one. Not a bare "1": lines end in numbers ("we're number 1"); not "v1": Apple's lyric search found 2 songs for "v1 woah, i just died in your arms", where "og" or "original version" left its answer as good.
- `stream_source/lyric_search.py` `apple_lyric_search`: Songs whose lyrics hold the words of `q`, by Apple Music's search, which matches a line half-remembered or out of order ("i walk a lonely road the only one that i have ever known"), where Genius wants it nearly as written. Only hits Apple marks with a lyric snippet, each as its Deezer track (by ISRC) with that snippet as "line". `sung`, if given, gets every song Apple found the words in, the ones past LYRIC_ROWS too: lyric_key -> (release date, place, name, artist), its earliest release's. `deep` asks for LYRIC_DEEP pages of 25 rather than 15 songs, where the first recording is often found (Gloria Jones's Tainted Love was 16th, Dolly Parton's I Will Always Love You 25th). Raises when Apple cannot be asked.
- `stream_source/resolver.py` `release_of`: The release itself on YouTube Music: same name, same artist, same length to 2s. A cut the catalogue did not ask for (live, remix, sped up...) is refused. The explicit copy comes before a clean one unless the catalogue's track is the clean edit; then the album breaks a tie between the single and the album's copy.
- `stream_source/resolver.py` `_candidates`: Uploads of this recording, best first. local_align.find is the editor's own search -- YouTube by plays and as Topic releases, and SoundCloud, judged by length and against live and remix cuts. YouTube Music's own release (release_of) comes first: it is the master the streaming services carry, and found in half a second. With an ISRC, that very pressing before it (isrc_release). wide: the search past them, for when they will not play.
- `stream_source/resolver.py` `keep_for_lyrics`: A Spotify id found for a song is kept under the song's name key too, where the lyric fetch for a player with no Spotify id of its own looks (LS.spotify_id_known): it goes to Spicy Lyrics straight away instead of walking the rest first. One the window found itself stays: local_player holds a playing song on it (2026-10-30).
- `stream_source/resolver.py` `want`: Resolve a song; `now` for the one asked to play, which goes before any coming up. `ahead`: a look-ahead (the player's next few), which gives way once its song is no longer coming up (set_ahead), and is not asked again soon for a song no copy was found for.
- `stream_source/resolver.py` `set_ahead`: The songs coming up now. Look-aheads for any other song give way: one not started yet is dropped, one running stops at its next step and its searches end (_passed). Ten quick skips left look-aheads for every song skipped past searching on for half a minute, 2026-12-08.
- `stream_source/resolver.py` `_from_plugins`: (a running plugin's audio for the song (plugins.audio_answer's dict), or None: none is on, none had it, or the song was picked by hand; the sources that timed out). A song every plugin said it had no audio for is not asked about again this run, until the plugins that are on change; one a plugin timed out on is asked again next time.
- `stream_source/youtube_music.py` `yt_related`: The artists YouTube Music's page for `name` lists under "Fans might also like", in its order: {"uri", "related": [{"name", "uri": "youtube:artist:<browse id>", "bid"}]}. For an artist Deezer cannot place: ShadyVox has no related artists and no radio there, and this row is The Chalkeaters, Scratch21, Your Favorite Martian, CaptainSparklez... (2026-12-17).
- `stream_source/ytdlp.py` `_audio_info`: yt-dlp's info for `url`: AUDIO_FIRST's for a YouTube link, the default clients' when it gave no link (`audio-first-missed` row). A link refused past its first 1 MB is asked for once more in a new session: the refusal sticks to the session (2026-12-16, every link of the running app's refused while new ones got 54 of 54), then the default clients are asked. A bot check from it is raised as it is: the default clients would be refused alike, and _audio takes it to MV._blocked.

## 2026-12-24: names as Apple writes them, and iTunes where Apple Music refuses

Deezer writes "zombae", in the artist's record and in every credit; Apple has zombAe. `in_apples_capitals` goes over the
finished answer (songs, guests, artists, albums; also an album's songs, read from Deezer after the ordering) and
takes Apple's spelling where only the case differs. An artist who sings a song both have is spelt as on that song,
since Apple may know two of a name (zombAe and Zombae). Only the case: "Mr Mayhem" and "Mr. Mayhem", "Yves" and "Yves!"
may be two people. In 64 recorded searches 11 names differed so, Apple's the better in most (twenty one pilots).

Apple Music's /search gives out: it answered 429 again after a handful of asks, an hour after the last bench; the
lyrics ask it too. Deezer alone then gave The Cranberries' Zombie for "zombae" and an album's songs for "home". iTunes' search (`ITUNES`,
no key, an allowance of its own of about 20 a minute, 0.3 to 1.1 s) stands in: it finds songs by a line, slips and other
scripts too. It gives songs only, so `_itunes_answer` makes the rest: the best result is the artist called exactly what
was typed, unless the first song is; albums are those of that artist's songs, or of the first song's artist. No ISRC,
so songs are matched by name, artist and length. It is asked only once Apple Music has refused, and left alone for a
minute when it refuses too.

Ten searches, Deezer alone against iTunes' order: right on top for 5, then for 10 (it starts with one, home, lin,
tayler swfit and zombae were wrong). Tests: test_apple_search, test_search_lines.

## 2026-12-24: artists of one name on one Deezer page

Deezer's page "Jades" is four artists: its latest release was a Spanish JADES' single, its picture the cover of a trance
single from 2008, and 25 of 53 releases were others'. Ledger had 14 of 19, Laszlo 12 of 34, zombAe 7 of 34. Apple has a
page for each. `namesakes.own_releases`:

- Apple's artists called just that (the search the page's wordmark needs anyway, kept; iTunes' where it refuses). One:
  done. More: the releases of all of them, in one ask.
- Who is meant: the one with most of the titles played here, else with most of Deezer's top songs.
- A release is another's when a namesake has one of that title within 45 days and the artist meant has not. Titles alone
  are not enough: singles leave Apple's list once the album is out, and a namesake may have the title from another year.
- Only when there is one: those on neither list are told by the code of their first recording (`songs?filter[isrc]`).
  All of NF's (MOTTO, LOST) are his by it, though on no list. One Apple does not have at all goes only from a page where
  a quarter is others', and only such a page takes Apple's picture.

0.3 to 0.5 s for a name with no mix, 0.5 to 1.4 s for a mixed one, asked when a page is shown and never for the pages
read ahead or for autoplay, which want songs and similar artists: Apple's search has a small allowance. NF, STARSET,
Linkin Park, slayr, Ado, che and Yves lose nothing.
Not covered: "similar artists' albums" on an album's page. Test: test_namesakes.

## 2026-12-24: whose picture an artist's is

In search Jades still had the trance single's cover, Deezer's picture of the page. Of twelve artists compared, Apple's was
better for slayr, che and smle (Deezer: an album's cover) and Laszlo (none), the same for NF and Ghost. But Apple's first
artist of a name is the wrong RoGue and the wrong Echo, so the name does not say who.

- `apple_search.sung_by`: up to three of the answer's songs by each artist alone, by Apple's ids. iTunes' track ids are
  the same ones, so it works for either search.
- `Portraits` asks `/songs?ids=...&include=artists` for all of them at once (0.2 s; not the search, which has the small
  allowance) and keeps the picture 30 days on disk by Deezer's uri. An artist with no such song keeps Deezer's.
- While it is asked the tile has no picture. The artist's page shows the same one, and hands on what `own_releases` found.

Test: test_apple_search.
