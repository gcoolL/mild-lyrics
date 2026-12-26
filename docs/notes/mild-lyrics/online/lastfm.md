# lastfm.py — Last.fm scrobbling

## 2026-10-22 — built

Looked into 2026-10-19, built
2026-10-22 once the API account was registered (key + shared secret in
`lastfm.py`; no callback URL, desktop sign-in doesn't use one).

- **Sign-in:** Settings ▸ Last.fm ▸ Account. `auth.getToken` (signed), the
  browser opens `last.fm/api/auth/?api_key=…&token=…`, and `auth.getSession`
  is asked every 4 s for up to 5 min (error 14 = not allowed yet). The session
  key goes in `<config>/lastfm.json`, mode 0600, and is listed under Storage ▸
  Forget credentials.
- **Now playing** once 3 s of a play have been heard while playing.
- **Scrobble** once half the song or 4 minutes has been heard (Last.fm's
  rule), never for songs of 30 s or less; unknown length = 4 minutes. Sent at
  that point, not when the song ends, so quitting mid-song still counts. The
  timestamp is the play's start (`Tracker.cur["t"]`). Autoplay's picks are sent
  with `chosenByUser=0`.
- **Artist:** the player's first `artists` entry when the metadata has the
  list (MPRIS), else the whole artist string. Never split on commas
  ("Tyler, The Creator").
- **Spotify plays are left out** unless "Spotify plays too" is on: Spotify
  scrobbles them itself when the account is connected.
- **Queue:** `<config>/lastfm-queue.json`. No answer or codes 8/11/16/29
  keep it and wait 1, 5, 15, then 60 min; a new scrobble asks again at once.
  Up to 50 per request. Older than 14 days is dropped (Last.fm ignores it).
  Any other refusal drops that batch. Code 9 (session revoked) signs out and
  keeps the queue for the next sign-in; signing out by hand clears it.
- `--no-persist` and fixture runs never read the session or send.

Fed from `Home.observe` right after the play tracker, so it sees exactly the
plays the play log sees. Credit: scrobbling shows no Last.fm data, so the API
terms' "powered by AudioScrobbler" credit (2.7) only becomes due if Last.fm
data (similar tracks, charts) is ever shown.

Test: `~/mild-lyrics-archive/tests/test_lastfm.py` (local fake server, 57).

## Lift — 2026-10-25

Docstrings shortened in `mild-lyrics/lastfm.py` on 2026-10-25. The full text of each is kept here under its function's name; the line numbers are that day's, after the shortening.

### module docstring

**line 1** — the module docstring

> Last.fm scrobbling: what plays here goes to the listener's Last.fm profile.
>
> Desktop sign-in (a token they allow in the browser, then a session key kept in
> lastfm.json), "now playing" once a song has been heard a moment, and a
> scrobble once half of it or 4 minutes has. Spotify plays are left out by
> default: Spotify scrobbles them itself when the account is connected. Notes:
> docs/notes/mild-lyrics/online/lastfm.md.

## 2026-12-12 — a loop scrobbles each time round

Looping a song (repeat one, Spotify's repeat-track) used to give one scrobble:
`play_log.Tracker` opened a new play only when the track id changed, and a loop
keeps the id. `Tracker._looped` now opens a new play when, for the same song,
the position lands under 5 s straight after a reading within 10 s of the end
(songs over 30 s, after at least 5 s heard). Each loop gets its own `t`, so the
Scrobbler's `(t, title)` key changes and it sends "now playing" and a scrobble
again, timestamped at that loop's start. Going back to the start mid-song
(Previous, a seek) stays one play. The play log gets one row per loop as well,
the same plays the scrobbler sees. Backup: `play_log.py.before-1212loopscrobble`.

## 2026-12-25: from PR #18 (slxxpy), the album's name only

Apple Music on Windows ends its albums in " - Single" and " - EP"; Last.fm's album pages do not. `track_of` takes that
off (`music.releases.SUFFIX`) for `APPLE_MUSIC`: "applemusic" is AppleMusic.exe's short name, "app" the Store version's,
which any other Store app has too.

The PR's other half, the artist and title, is below.

## 2026-12-25: the most played spelling, from PR #18 (slxxpy)

Last.fm has a page per spelling, so "A & B", "Title (feat. C)" or a translated title puts a scrobble beside most people's
plays. `online/lastfm_names.py` writes the song in up to 8 ways (`spellings`: the artist line as it is, with commas, the
lead alone; the title with and without its guest; the names at home, `sources.native`) and reads the scrobbles off each
one's page. On the real pages: YOASOBI, 怪物 5.5M and Monster 428k; femtanyl 2.1M, "femtanyl & ISSBROKIE" 69k. Page
counts are read because `track.getInfo` answers error 33, "Pro Required".

Different from the PR:

- A page that did not answer is None, one that is not there is 0 (a 404). One None and nothing is chosen or kept: the
  missing one may be the most played. The pages then rest for `NAMES_REST`, so a bot check does not cost every song 8 asks.
- Where the names at home could not be asked for, the best of the rest is used for that play and not kept.
- Another spelling needs `TIMES` (2) times the plays. Last.fm joins some spellings into one page ("Earth, Wind & Fire" and
  "Earth, Wind, Fire" give the same number), and a near tie is no reason to rewrite what the player says.
- An artist the player lists by itself is whole. Without a list "Tyler, The Creator" is still tried as "Tyler", which
  loses 40.6M to 9k.
- Asked once `NP_AFTER` has been heard, just before "now playing", so not for songs skipped past. A song skipped while
  the pages load is not announced.
- Not in Offline, nor before the sources are agreed to (`Scrobbler.looks`, `may_look`): the player's spelling goes.
- "+" and "/" in a name are written as Last.fm's own links have them; "+44" was a 404 otherwise.
- The pages are asked for gzipped and read until both counts are in: one read of 16 KB, 1 to 3 s a song.

The request has a browser's headers. Under the program's own name most asks met a page that checks for one.
A choice is kept 30 days in `lastfm-names.json` (artist, title, when); signing out and Forget delete it. "Most played
spelling" (`lastfm_names`, on) turns it off. Tests: test_lastfm_names.py, local server only.
