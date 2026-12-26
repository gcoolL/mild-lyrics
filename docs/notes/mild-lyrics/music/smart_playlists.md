# smart_playlists.py

## 2026-12-22: playlists that fill themselves

Kept in library.json under `smart` (name, rules, order, limit), shown beside the others, URI `mild:smart:<id>`. The songs are worked out when shown, from the play log, the library and the files here, so they work offline and are never stale.

Rules: plays, skips, last heard, liked, artist, lyric type, on this computer. All or any of them.

`pool` groups every play, liked song and file by title and first artist. On 6,562 plays, 907 liked songs and 14,466 files it takes 112 ms the first time and 17 ms after (names are memoised); a pick is 4 ms. It is made again when a song ends or the library changes, not per frame.

Such a playlist cannot be added to or reordered by hand.

Tests: test_smart_playlists.py.

### Songs not played yet

"Also songs not played yet" (`fresh` in the rules) adds never-played songs, from the library and from Deezer. Rules about plays, skips and when a song was last played do not count for them; the others do. Hidden songs and artists stay out.

- With an artist rule: that artist's songs (`dz_songs`, one ask, up to 100, kept 6 h). A text that is no artist's name takes up to three known artists with it in their name.
- Without: up to 10 songs each by the 8 artists most played among those that fit. Otherwise "plays at least 5" would let in every unplayed file.

They sort with the rest, best known first, and a full playlist keeps a quarter of its limit for them. Offline, only the ones on this computer.

## 2026-12-24

The songs a smart playlist picks from are kept with `Home.made`, whose key holds the lists it compares. The old key had `id()` of the liked songs without holding them, so a new list at the freed address could pass for the old one. Rules about kinds of lyrics follow `Kinds.rev`: the size of the map did not change when a known song's kind did.

The rules' window is in `home_pages/smart_rules.py`, loaded when it opens; `smart_playlists.dialog` still makes it.
