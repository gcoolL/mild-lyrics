# spotify_versions.py — "Spotify: find all versions" (12-17)

File → "Spotify: find all versions…" in the TTML editor. It lists every Spotify copy of the
song on two tabs:
- **Same recording:** the copies one lyric's timing fits.
- **Other cuts:** sped up, slowed, remix, live, edit, other "Version", an added guest, or
  another length.

Each id has its own Copy button. Each tab has Copy all and Copy selected ("id1, id2, id3").
Copies search doesn't give are shown in bold. Nothing is written into the TTML (the user's
choice).

## What Spotify answers (checked live 12-17)
- spclient `metadata/4/{track,album,artist}/<gid hex>?market=from_token` answers in
  **protobuf** whatever the Accept header says. CosmosAsync then fails to parse it. So the
  page fetches the raw bytes with the session token (AuthorizationAPI) and returns them as
  base64, and `decode()` reads them.
- The numbers are zigzag sint32: track length, track number, and the date's
  year/month/day. A length of 270770 is 135385 ms, and a year of 4052 is 2026.
- Track fields: 1 gid, 2 name, 3 album (1 gid, 2 name, 4 type, 6 date), 4 artist,
  7 length, 10 external_id (isrc), 11 restriction (2 allowed, 3 forbidden; allowed "" means
  plays nowhere), 13 alternative, 36 canonical uri (the copy played in its place).
- Album fields: 11 disc (3 track gids, no names), 14 restriction, 35 canonical.
- Artist fields: 5 album, 6 single, 7 compilation, 8 appears-on groups (1 album gid).
- This Spotify build has no `searchDesktop` definition, so it uses `searchModalResults`
  (topResultsV2), as lyrics_gui does. getAlbum works, even for withdrawn albums.

## Withdrawn copies are linked one way only
Example: 5mL6l4a5voBbudx7PWwMpM, "wordle freestyle" by ToxiPlays. It is the original
single from 2026-06, on album 655vHy…, and now plays nowhere. Its metadata names
14fOcm… (the album copy) as canonical and as an alternative. Its album's canonical is the
current single, 6rfpI9…. **Nothing links back to it:**
- not the visible tracks (no alternative points to it),
- not the artist's release groups,
- not the visible album,
- not MusicBrainz (the ISRC has only 14fOcm),
- not ISRC search (QZN882604635 gives 0 tracks).

So every one-way link ever read (old → canonical) is kept both ways in
`~/.cache/mild-lyrics/spotify-versions.json`. A search that finds the copy in use then
finds the old one through that file ("seen before"). The hidden id has to be given once,
in the dialog's "Spotify track" field or to the CLI. There was no automatic source:
spotify-ids.json keys are hashes with no names, and Liked Songs held only the relinked
copy (14fOcm).

## Limits
- Each page call takes at most 12 s (the CDP socket gives up at 15 s), in batches of 8.
- At most 400 tracks are read, and 150 releases from each of up to 4 credited artists.
- Measured on Espresso (927 releases), 12-17:

  | Search | Time | Same recording | Other cuts |
  |---|---|---|---|
  | 80-track limit | 7 s | 73 | 6 |
  | 400-track limit | 7 s | 173 | 25 |
  | All releases (`--all`) | 4.5 min | 173 | 27 |

  The track limit was the bottleneck, not the release limit.
- A "Search every release" button was tried and removed: it took minutes for 2 more copies.
  It stays as the CLI's `--all`, for checks.
- Web sources checked for a withdrawn copy, 12-17; none has it:
  - web search, for the id and on open.spotify.com;
  - the Wayback Machine (CDX);
  - song.link (public API deprecated, 401);
  - Last.fm, Tunebat, Musicstax and Chosic (bot walls or 403); songbpm (no search page, 404).
  The copy in the example was an album pre-order bonus, replaced at the album's release.
  A shared list of links between installs was turned down by the user: it would track what
  people play.

## Paged track search (12-17, after "Counting Stars misses versions")
- searchModalResults gives only ~23 top results, so it missed most label compilations.
- The search page's own `searchTracks` query is paged, 100 at a time. Spicetify doesn't
  expose it until the search page has been opened, so it is built from its hash, found
  in xpui-routes-search.js: `new (D.searchModalResults.constructor)("searchTracks",
  "query", <hash>, null)`. If a Spotify update changes the hash, the paged search logs an
  error and the rest still runs.
- The first page's totalCount says 100 when there are more (the next page says 135).
  Pages are asked while they come back full.
- It is asked for each of the song's ISRCs (MAX_CODES 4) and for "title artist" (200
  rows, kept only where the title and artist match).
- Counting Stars: 130 copies in 8 s. A read of all 1232 OneRepublic releases finds 137,
  but takes ~1300 requests. That tripped Spotify's GraphQL rate limit (429), which also
  slows the Spotify app's own pages. The 7 extra are compilations with the same ISRC that
  search's index leaves out.
- A shared ISRC alone no longer means the same recording. Apple gives a song's other
  versions' codes too (Counting Stars 2023 Version), so the length and version words must
  agree as well.
- GraphQL 429: each page call waits and asks again, twice at most. A refused release is
  logged, no longer counted as an empty one.

## "Search every release (slow)" (12-17, user asked for it back)
- It opens every release of the artist's, GENTLE_POOL (4) at a time, and the tabs fill in
  after each CHUNK (Partial signal in app.py). The tooltip warns that Spotify may lag after.
- Counting Stars: 136 in 67 s, against 130 in 8 s for Find. The 6 extra are compilations
  that search leaves out.
- Spotify answers some track metadata as JSON, not protobuf (the same field names; the
  copy in use is `canonical_uri`). Example: 2tpWsVSb9UEmDRxAl1zhX1, the original on
  *Native*, which was dropped as unreadable until decode() accepted both formats.

## Window, reworked (12-17): editor/versions_ui.py
- The window now lives in its own file; app.versions_dialogue only opens it.
- **Top row:** title, artist, an optional Spotify link, Find, and "More ▾" (MoreButton: its menu gets its own background, since the new look's "QDialog QWidget { background: transparent }" made it see-through), which holds
  "Search every release" with its cost spelled out.
- **Summary line:** the original (its release, year and length), how many copies search
  doesn't show, and your country. The search notes are in its tooltip.
- **Lists:** a segmented switch for Same recording / Other cuts, with counts, plus Copy
  all and Copy selected. Each copy is a two-line row with tags ("original", "+0.5 s",
  "not in search", region, version words), its id and a Copy button.
- **Length:** Same recording has the copies of the original's length first, then one
  group per length (a tenth of a second apart), nearest first. Each group has a
  "Copy these" button. Other cuts are sorted by how far their length is off.
- **The original:** the earliest copy, by full release date, on the artist's own album or
  single. A tie goes to the album. With no such copy, the commonest length is used.
  Counting Stars: *Native* (4:17.3), though 125 compilations run 4:16.8.
- **Remembered links:** kept only where the old copy plays nowhere or search didn't list
  it. Before this, every compilation's link to the copy in use was kept: 339 ids after
  one day of tests. The file was reset on 12-17 to just the ToxiPlays link.

## Compared with SpotMatch (12-17)
- SpotMatch (github.com/TheX24/SpotMatch, MIT) gave the user 136 Counting Stars ids. It
  shares 129 with our 135.
- Its 7 that we lack are all withdrawn compilation copies that play nowhere and name
  *Native* as the copy in use, e.g. 1BqlZhJZVEh7RnyFZMnZU0 "Weekend @ home". Our 6 that
  it lacks are compilations sold in BE/FR.
- "Plays nowhere" was checked: the full metadata, fetched without a market, also says
  countries_allowed "". Asked with market=from_token, Spotify answers with a short form.
- Our logged-in searchTracks (BE) never lists them, even 1000 deep, for "title artist",
  "artist title" or the title alone.
- SpotMatch searches with SpotifyScraper: an **anonymous** token from an embed page
  (open.spotify.com/embed/track/<id>, `__NEXT_DATA__` accessToken), then searchDesktop
  (hash eff59fa0…) on api-partner.spotify.com/pathfinder/v1/query, header
  app-platform: WebPlayer, 50 a page up to 1000, with several wordings.
- Tested with the user's OK: an anonymous search 1000 deep finds **0 of the 7**. Wordings
  tried: "Counting Stars OneRepublic", "OneRepublic Counting Stars", "Counting Stars",
  "Counting Stars Native", and the website's own album wording for the user's start track
  (0ODlVrTszrfOYlnYVQaVKE), "Counting Stars GOOD BYE 2020! SEE YOU NEVER!". So no account,
  alone, is not it.
- SpotMatch's other sources were tested here too, also 0 of 7:
  - OneRepublic's release list, with and without a market;
  - its GraphQL appears-on (1000) and discography;
  - 198 playlists from a playlist search, raw track lists (playlist/v2);
  - album search, 807 albums for "Counting Stars OneRepublic" and 1000 for "Counting Stars".
- The 7 compilations are live: "Emotional Pop" has 30 of 30 tracks playable, and its track
  list still has the old id 6C79pdBrlEpttu9DpjkK4E, marked playable (relinked to *Native*).
- The website (WEB_SEARCH_OPTIONS: 20 pages × 3 passes, no releases or playlists) sends
  every request through Cloudflare WARP (SPOTMATCH_PROXY socks5://warp:40001). Spotify
  then sees the country of a Cloudflare address, and anonymous search follows the caller's
  country. That is the one difference left: a regional view of search, not another
  method. It fits our 6 BE/FR compilations that SpotMatch lacks.
- The ToxiPlays withdrawn single (5mL6l4a5voBbudx7PWwMpM) is missing from SpotMatch too
  (the user, 12-17): only its id reaches it.
- Not done: routing requests through another country (VPN or proxy). Such copies are
  reached by pasting one id, which is then remembered.
- The Web API (api.spotify.com) answers the desktop token with 429, and the Retry-After
  grows each time (10 s, then 47 s), so it isn't usable.

## Every credited artist (12-19)
- Find used only the first name of "A, B": search was "title A", a copy had to credit A,
  and only A's first 150 releases were read ("appears on" last in that list).
- Run once per artist as lead on 12 multi-artist songs, 3 had copies missed:
  - In And Out Of Love (Armin van Buuren, 1434 releases): 125 copies, mostly remixes
    and set mixes, 78 past his release #150, 47 not in his list.
  - FRIENDS: 4 copies of the same recording (one ISRC). Three are compilations at
    Marshmello's releases #514–735, one is on Anne-Marie's *Speak Your Mind (Deluxe)*,
    which his list lacks.
  - La même: "Vianney, GIMS" on *Le concert* (not in GIMS's list), and two live
    copies credited to Vianney alone.
  - 0 missed for the other 9.
- Now every credited name (up to MAX_ARTISTS 4) gets its own "title name" search and
  paged search. A copy is related if it credits any of them, and each one's catalogue
  is read up to MAX_ALBUMS. The original may be on any credited artist's own release.
- After the change: all 132 missed copies are found (Armin 96 → 227, FRIENDS 221 → 225,
  La même 18 → 21). Find takes 10–14 s instead of 5–7 s, with 20–65 page calls and no 429s.
  The originals stayed the lead singles.

## Running it
- CLI: `.venv/bin/python -m editor.spotify_versions "title" "artist" [id] --want <id>`
- Tests: `.venv/bin/python -m unittest tests.test_spotify_versions` (fake catalogue,
  one-way links remembered, protobuf decoding).
