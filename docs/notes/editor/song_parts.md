# `editor/song_parts.py`

## 2026-12-23: Verse, Chorus and the rest

A song's parts are kept, shown as headings in the line list, and written to the TTML as one `<div>` each:

    <div begin="01:10.596" end="01:33.884" itunes:songPart="Pre-Chorus">

A song in which nothing is named is written as one plain `<div>`, as before.

**Names.** `mild-lyrics/part_names.py`; see its own notes.

**Where a part is kept.** On each line, as `Line.song_part = (key, name)`. Neighbours with the same key are one part. The key is needed because the same name often follows itself: 65 files with names looked at here have Verse after Verse 49 times and Chorus after Chorus 39 times. A mark on the first line only was the other way to do it, but then deleting or moving that line would have to change the next one, which in a session may be held by somebody else.

Not to be confused with `Doc.parts`, the groups of lines timed together. Those are never saved.

**Naming.** One selected line names everything from it to the end of its part, so a song is done by going down it: Intro at the first line, Verse where the verse starts, and so on. Several selected lines name only themselves, and each separate stretch becomes a part of its own. From the line menu, the word menu, Lines > Song part…, a key (none set by default), or a click on a heading.

**Lines that move.** A new line joins the part of the line it is written after. A moved line joins the part it lands in, unless its whole part moved with it. Dropping a line on either side of a heading is how it changes parts without changing place: `reorder_lines(onto=...)` is the line it was dropped on.

**"No part".** Lines after a named part that are in none get a "No part" heading, or they would read as belonging to the part above. Lines before the first part have no heading.

**Text.** Edit as text shows the headings as `[Verse]` rows, and pasted lyrics may have them (`[Verse 1: Artist]`). A bracketed row that is not a known name stays a lyric line, unless that name is already used in the song. Genius imports bring their headings along; there every header counts, known or not.

**Files that name nothing.** Several `<div>`s with no names are read as no parts at all: other tools use a `<div>` for all sorts of things. In a file that names some, the unnamed ones are kept as unnamed parts.

**In a session.** The part travels with its line (`"p"`), left out where there is none.
- Naming a part goes through even when somebody holds one of its lines, as it changes none of their words. The two edits are merged on the host (`merge_part`).
- An older editor ignores `"p"`. What it sends back has none, which is read as "not changed", so it cannot wipe a name. `digest` leaves parts out, or the two would ask each other for the whole lyric over and over.
- With an older host, names reach the others while it passes edits on, but not somebody who joins later.

Checked with 59 files that name parts and 149 that do not: parts and words the same after a trip through the editor.

Tests: test_song_parts.py.
