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
