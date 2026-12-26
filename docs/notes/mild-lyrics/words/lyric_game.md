# `mild-lyrics/words/lyric_game.py`

## 2026-11-16 — lyric games

After LyricsTraining (fill the gaps) and Typing Tube (type along). Ctrl+G
picks a game for the song on screen; Ctrl+G or Esc ends it. Never saved
except the best score per song and game (`games.json` in the config folder,
by folded title and lead artist).

  * **Gaps** (easy 12%, medium 28%, hard 50% of each line's words, only
    words of 3+ letters): the chosen words are blanked in the lyric column
    (`Game.masked`, applied in `build_lines`) and the card at the bottom
    shows the current line with its open gap. Type the word as it is sung.
    10 points a word, 5 more if it is finished before the line's end plus
    `GRACE` (0.6 s). When the line ends with its gap still open, the song is
    paused (PlayPause) until the word is typed or given up (Tab), then
    played on. A listener in a listen-along, and a station, are never
    paused: the gap is missed and the game goes on.
  * **Type along**: every word of every line; a point a letter, 5 for a
    line typed in time. It never pauses.

Typing is matched on `fold`: letters and digits, no case, no accents, so
"cafe" types "Café" and spaces or apostrophes are never wrong. A wrong
letter is a slip (the card flashes red; Gaps take 2 points). Lines in
scripts a keyboard here does not type (`LATIN`), ad-libs, credits and breaks
are not played; romanised typing for Japanese, Chinese and Korean is not
built.

While a game runs, a printable key with no Ctrl/Alt/Meta is the game's, so
Space and the one-letter keys do not reach the window; Ctrl keys still do.
A seek (more than 1.5 s off the song's own pace) moves the game to the
line there, with skipped lines not counted as missed. Another song ends
the game.

Found while building it: `rebuild_lines` made new line dicts without bumping
`_ink_gen`, so the Spicy renderer's layouts, keyed by `id()` of a line,
could match the freed dicts at the same addresses and draw the old text.
It bumps it now; any rebuild (interlude setting, credits) had the same risk.

Tests: `tests/test_lyric_game.py` (37, the rules), `tests/test_lyric_game_ui.py`
(17, the real window offscreen over a made-up song). Not played by a person.

## 2026-11-21 — romanised lines

A line in a script not typed here (`LATIN` fails) is now played on its
romanisation when it has one (`typed_as`): the romanised syllables
(`syls_roman`, the same indexes and timings as the line's own), else
`text_roman` timed as the line. A romanisation that is itself partly in
another script is not played. Typing folds as before, so "tokyo" types
"tōkyō" and pinyin needs no tone marks.

  * Gaps blank the word in both scripts in the column: the romanisation, and
    the line's own syllables under the gap (same indexes). A line with only a
    romanised text has no map onto its own script, so the line as written stays
    whole there.
  * The card shows the line as written, small, over the words to type, with
    the open gaps blanked in it the same way (`Game.own_shown`).
  * What is typed is whatever the reader gave: kanji with no kana around them
    can be read as Chinese (東京 → dōng jīng), the same reading the column
    shows under the line.

Tests: `test_lyric_game.py` (45), `test_lyric_game_roman_ui.py` (8, a
Japanese line in the real window offscreen).
