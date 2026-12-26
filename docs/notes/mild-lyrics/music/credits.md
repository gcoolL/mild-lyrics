# `mild-lyrics/music/credits.py`

## 2026-11-16 — song credits

After Roon's and Tidal's credits. The Song page has a Credits card under
Sources: Written by, Produced by, Mixed and engineered by. Each name opens a
page of the songs that person wrote. Settings ▸ Home page ▸ Song page ▸ Song
credits switches it off (then nothing is asked).

Where it comes from:

  * MusicBrainz, through `stream_source._mb` (one request a second, the
    app's own client name). The recording is found by the song's ISRC when
    the row has one, else by title and lead artist; then one lookup with
    `artist-rels+work-rels+work-level-rels`. Writers sit on the work,
    producers and engineers on the recording.
  * A song has many recordings there (album, video, live) and most carry no
    producer. `order` puts the ISRC's own first, then those within
    `LENGTH_SLACK` (4 s) of the song, drops videos and matches under score
    90, and `lookup` reads at most `TRIES` (2), keeping the fuller answer.
  * Until MusicBrainz answers, and when it knows nothing, the playing song's
    own lyric file is used if it names writers (`SongWriters`, as Apple's
    TTML does). Those names have no id; their page looks the name up first
    and needs an exact match at score 95.

A person's page is one request: `work?query=arid:<id>`, up to 100 works,
most recorded first. A work lists its writers, not who performs it, so a
row is played by name as its first other writer (usually the performer),
or as the person when they wrote it alone. That guess is wrong for a
writer-only credit list; the search by title still tends to land.

Answers are kept in `home/credits.json` in the cache: a month for an
answer, three days for "nothing known" (credits get added). A failed
request is not kept, and not asked again in the same session. Nothing is
asked offline.

Tests: `tests/test_credits.py` (20, a stand-in MusicBrainz),
`tests/test_credits_ui.py` (8, the real window offscreen). MusicBrainz was
asked for real five times while building this, to read the shapes.

## 2026-11-17 — Apple Music first

Apple Music's catalogue has a credits endpoint (`songs/{id}/credits`) that
answers to the web player's token the app already reads. It returns role
categories: composition and lyrics, performers with their instruments, and
production and engineering with each role named. On the test song it
listed 5 writers, 3 producers, 3 performers and 8 engineers; MusicBrainz
had the writers only. `credits.best` asks Apple first and MusicBrainz when
Apple has nothing or fails. A fourth group, "Performed by", shows each
person's roles in brackets.

Apple files covers under some ISRCs: the ISRC filter for that song
returned only a cover band's single. So the song is the ISRC's row by this
artist within the length slack, else a catalogue search by artist and title
under the same test (`_same_song`, `_same_artist`, `_near`). Kept answers
moved to `s2|` keys, so MusicBrainz-only answers are asked again.

Apple names have no MusicBrainz id. A name's page looks the person up by
name, as it already did for names from lyric files.

TIDAL is said to have the best credits. Its only documented route is the
developer API, which needs its own client registration, and whether that
API serves credits was not checked. Using another client's token was not
tried. Not built.

Tests: test_credits 29 (Apple parsing, the cover passed over, the
fallbacks), test_credits_ui 8. Apple was asked for real four times to read
the shapes.

## 2026-12-26 — "UNKNOWN WRITER" is nobody

Apple's credits, and the lyrics that carry them (Spicy Lyrics, lrc.red), hold a placeholder where a song was registered
with a writer nobody named: "UNKNOWN WRITER", "NM UNKNOWN WRITER", "-". On "I Love You So" (The Walters) it stands beside
all five real writers. `no_writer` in `sources/contributors.py` knows them, and `writers_of(doc)` is a lyric's songwriters
without them. Used under the lyrics, in the info panel, on the phone remote and the song page (kept answers through
`named`), in the review's "no songwriter credits", and in the editor's lookups. A lyric that names only a placeholder
counts as naming nobody, so another source's writers are taken.

The whole name has to match. Of the 5,816 names in one cache, "Unknown Brain" and "A Ghoul Writer" are people, and
"[traditional]" says something. The documents themselves are not changed: a kept, exported or shared lyric still holds the
name as it came. Test: `test_no_writer.py`.
