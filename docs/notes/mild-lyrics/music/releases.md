# Releases a song is on (releases.py)

## 2026-11-28: single covers and every album

The song page shows the cover of the song's single and still links the album it
is on. When the song's own release is its single, the link goes to the album or
EP it was later put on. Every release found is also listed under "On these
releases".

No one catalogue has it all, measured on the two songs this was built for:

- It Might Be Time (Tame Impala): Deezer and Apple fold the 2019 single into The
  Slow Rush. Only MusicBrainz still has the single, and the Cover Art Archive
  has its cover.
- From the Start (Good Kid): MusicBrainz lists only Good Kid 4. Deezer and Apple
  both have the single as well.

So `of()` merges all three by name (`key()`: " - Single" and feat clauses
dropped, editions kept):

1. MusicBrainz: the recordings under the ISRC (or a search with score 90+ and a
   length within 4s), then their official release groups. Compilations, live
   sets, remixes and DJ mixes are left out. Their cover is the CAA release-group
   front, used only when no other source has one, and only after a HEAD request
   confirms it.
2. Apple: one iTunes song search. A collection counts when it has the same title,
   artist and length and is not a "Various Artists" set. Its `releaseDate` is
   the song's date, not the collection's, so no year is taken from it.
3. Deezer, last: the lead artist's releases. They add a page and a cover to the
   releases already found, plus the single named after the song. When several
   singles share a name, the first one out wins (Deezer has three "Dracula"
   singles).

Answers are kept in the credits store under `rel1|`. They are asked for only
when a song page is opened. Lists and tiles still show the album cover the
catalogue gives, because asking for each row would run into MusicBrainz's limit
of one request a second.

A release with no Deezer page (the It Might Be Time single) opens the album page
by name. That page may find nothing for it.

## 2026-12-13: a song's guests are part of it

Barely Breathing (From Ashes to New, on Blackout, 2023) showed the cover of its
2024 single "Barely Breathing (feat. Against The Current)": `key()` drops feat
clauses, so the solo song took the feat version's single as its own.

`of()` now takes `others`, the song's artists after the lead. Its guests
(`guests()`) are those names plus its title's feat clause, and `fits()` checks
each copy against them:

- A copy naming different guests is another song. So is a copy naming guests
  when the song has none.
- A track (a MusicBrainz recording with its artist credit, an Apple song with
  `artistName`) naming no guests is the solo version, so a song with guests
  turns it down.
- A release *name* without a feat clause (an album) may still hold either
  version.

The single is picked only among the releases that fit. Keys moved to `rel3|`,
and the key now includes every artist, so the old `rel2|` answers (some
wrong) are no longer read.

## 2026-12-14: a single apart from its album, and the song's genre

Popular Monster (Falling In Reverse) showed as a single, though it is the title
track of the 2024 album. `_add()` merged releases by name alone, so the 2019
single and the album of the same name became one release: a single in one
lookup, an album with the single's date and page in the next.

- `slot()`: a single is kept under its name plus "|single", so it no longer
  merges with an album or EP of the same name. An EP and an album with the same
  name still merge ("X - EP" on Apple, an album on MusicBrainz).
- `of()` returns `"genre"`: Apple's `primaryGenreName` for the song, else the
  genre on the Deezer page of its single (one more request, only for a single).
- Keys moved to `rel4|`; the old `rel3|` answers (some merged wrong) are no
  longer read.

Song page (home_pages.py `page_song`):

- A title track (album name = song name) links its album when the releases
  have an album by that name, using that album's page, not the single's.
  "Single" waits for the releases while only the names matching say so.
- A song with no album: "Single · Rock · 20 November 2019", the genre a link to
  its page, the day in full (it has no album page to show it).
- "Appears on" shows once the song is on any album or EP (it needed two
  releases before), albums first, then its single.

Test: tests/test_releases.py (offline).

## 2026-12-22: everything a song is on

"Appears on" showed one row, without compilations, soundtracks, live sets or a second single. It is now last on the song page and lists all of them.

- `of()` returns `"more"` beside `"albums"`, so the album a song links to is still never a compilation. `said` is what kind it is.
- MusicBrainz lists 25 releases with a recording. One with that many is read again from `release?recording=`, 100 at a time (`_all_releases`). Four recordings are read, not two.
- Deezer: one song search (`artist:"" track:""`) gives every album with the song, deluxe editions and others' samplers too.
- Covers are checked six at a time.
- `"partial"`: a source did not answer (MusicBrainz's 503s). The answer is kept, and asked for again once a session.
- A compilation's tile has no artist (`by` is ""), so its page is found by name alone. One only MusicBrainz or Apple knows may not open.
- The album the row names shows before, or without, an answer. Keys moved to `rel5|`; offline, a `rel4|` answer is still used.

Live: Numb gives 4 albums, its single and 9 more in 18 s, on a thread.

## 2026-12-22: editions missing from "Appears on"

Phone (Interlude) did not list Half Blood (BloodLuxe), for two reasons:

- Deezer's field search (`artist:"" track:""`) finds nothing for slayr, while a plain search lists both editions. `_deezer_songs` asks the plain one when the first is empty.
- The upload playing was 112 s and every release has 128 s, so `LENGTH_SLACK` dropped them all. When nothing at all is found, `of()` asks once more with the song's length on Deezer (`own_length`). A song with any release at its own length is not asked again, so another cut's albums do not mix in.

Keys moved to `rel6|`; offline, `rel5|` and `rel4|` answers are still used. Test: test_releases.

## 2026-12-24: a B-side's single is not the song's

High Voltage showed the cover of One Step Closer: it is a B-side on that CD, and with no single named High Voltage, `of()` took the first single the song is on. The song page puts the single's cover over the album's.

- `named_for(name, title)`: a single is the song's own when it is named after it, or is a double A-side with it as a half ("A / B"). The title may carry a tail that is no other cut: "(From ...)", "- Remastered 2024".
- With none, `"single"` is None and the page shows the album's cover. The other single stays in `"more"`, so "Appears on" lists it, and its date still counts for the song's first day out.
- Kept `rel6|` answers are put right as they are read (`own_single`), not asked again.

Test: test_releases.

## 2026-12-24: whose compilation it is

- A release Apple credits to somebody else (`collectionArtistName`) is marked `others`. `said: "compilation"` alone does not tell: MusicBrainz says it of an artist's own Greatest Hits too.
- `past_set(got, title, album)`: where the album a song's row names is such a release, the song's own first album, else its single. None for a film's or game's album, for the album its title names, and where that set is all there is.
- The song page goes by it (`Song.off_set`) and tells the kept card (`Resolver.refuse`), so the player and every list have it too.
- Keys moved to `rel7|`; offline, `rel6|` and older answers are still used.

Test: test_off_sets.
