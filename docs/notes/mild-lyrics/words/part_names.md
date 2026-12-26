# `mild-lyrics/words/part_names.py`

## 2026-12-23: what a part is called

Apple's lyrics guide recommends Verse, Chorus, PreChorus, Bridge, Intro, Outro, Refrain and Instrumental, and allows any other value. The files Apple Music serves use PostChorus as well.

- **Pre-Chorus and Post-Chorus are written with a hyphen**, on screen and in the file. Apple writes PreChorus and PostChorus; those are read as the same names. A tool that looks for exactly `PreChorus` will not find it in a file saved here.
- **The attribute** is `itunes:songPart`, as in the files Apple Music serves (541 of 565 divs looked at). Its guide says `itunes:song-part`; both are read.
- Any other name is kept as it is ("Entire" is one Apple files have).

**Other languages.** The names are English whatever the song is sung in: Apple's files for Korean and Tagalog songs use the same ones. What differs is the headings on Genius pages and in pasted lyrics, which `known` turns into one of the names:

- Numbers, artists and accents are dropped, and "Hook" is a Chorus.
- `_ALSO` has the usual words in about twenty languages, from "Refrein" and "Nakarat" to "サビ" and "副歌". A chorus word with a "pre" or "post" of its own language on the front ("Pós-Refrão", "Предприпев") is the part before or after it.
- `_THERE` is for words that mean something else in one language. "Refrain" is the chorus in French, German and Dutch lyrics and a part of its own elsewhere; "Part 1" is a verse in German only. The language is read from the words (`language.guess`), and where it is unclear the English meaning stands.
- Whole words only, so "[Universe]" is not a verse.

The word lists are from general knowledge, not counted on real pages. A heading they miss keeps its own name on a Genius import, and stays a lyric line in pasted text.

`genius_roman.voiced_lines` gives each row the header it is under; `lyric_sources.parse_ttml` puts `SongPart` ({"Id", "Name"}) on each line of a document, and `lyric_doc.render_ttml` makes a `<div>` of each run of them.
