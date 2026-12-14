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
