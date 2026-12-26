# `editor/collab.py`

## 2026-12-23: song parts

Which part of the song a line is in travels with it. How that is merged, and what an older editor makes of it: song_parts.md, "In a session".

## 2026-12-23: nothing typed is lost, and one person at everything

**Edits while there is no host to send to.** A joiner whose connection is gone, and everybody while a session moves to another host, used to have each edit undone. Now they stay (`Member.kept`) and are carried onto the host's lyric on return. `rejoin(doc)` takes three lyrics: `base()` (what the host is known to have), the joiner's own, and `landed` (the host's now), and `rebase` merges them line by line:

- changed on one side only: that side's.
- changed on both: `merge_line` word by word. The same words changed on both sides: the host's stay, and the line is returned as `lost`, which is what sends the joiner's version to Recover.
- a line somebody else holds by then: theirs stays, same as above.
- lines added here are kept beside their neighbours; a line deleted here goes only if nobody touched it there.

`base()` is not simply the last shared lyric: an edit that was sent but never answered (`flight`) may or may not have reached the host. Its inverse (`inverse(doc, ops)`) is kept with it, so an edit that did arrive is seen as changed to the same thing on both sides, which is no clash. `test_collab_solo` runs 150 random absences and checks that both ends agree afterwards.

**Edit everything** (`Host.solo`) replaces Freeze. While somebody has it, `holds()` and `claims_now()` answer empty and `may_edit` refuses everybody else. The lock table itself is left alone, so every cursor and claim counts again the moment it ends. It ends with Done, when the host takes it back, or when that person leaves. In `who` it goes out as `solo`, along with `frozen`, which is what an editor from before understands: that one simply cannot edit meanwhile.

**Asking and giving**: `ask` (None: the whole lyric, which only the host answers), `give`, `keep` and `solo` from members; `asked` and `answer` to them. All of it is behind the "solo" entry of `CAN`, because an older editor leaves on a kind it does not know. Two asks from one person within ASK_GAP are one.

**What a cursor holds.** A selection of more than SEL_HOLD (8) lines holds the cursor's line only: select-all used to hold the whole song. A cursor untouched for HOLD_IDLE (2 minutes) lets its line go; claims stay. The host decides that in `tick()`, and it sends something only when a hold really changed, so an idle room still costs no messages. Typing in a line's box sends nothing by itself, so the window says "here" again once a minute while it goes on (`Controller._still`).

`Host.moving` / `Member.moving` keep "the session is on its way to a new host" apart from `offline`. A member treats it as offline (`_move`), because an older host's next `who` would clear it.

## Lift — 2026-10-25

Docstrings shortened in `editor/collab.py` on 2026-10-25. The full text of each is kept here under its function's name; the line numbers are that day's, after the shortening.

### module docstring

**line 1** — the module docstring

> Timing one lyric together: what travels, who holds what, and who decides.
>
> Nothing here knows about Qt or the network. The window hands it documents and
> messages; it hands back messages to send and changes to apply. That is what
> lets two and three people be tested in one process with a list for a wire.
>
> THE SHAPE. One person hosts and is the authority. Everybody else's edits go
> to the host, which checks them against who holds what, applies them to the
> one true document and tells everyone -- the sender too -- what happened.
>
> WHAT AN EDIT IS. The editor changes its document in place, in some three
> thousand lines of operations, and nothing about that is going to grow a patch
> format. So an edit here is a DIFF: the document now against the document as
> last agreed (`shared`), line by line, by each line's uid. A line that changed
> is sent whole. A song is a few hundred lines at most, and comparing them is
> dataclass equality, which costs less than one repaint.
>
>     set    {o:"set", u:uid, l:line}   a line, new or changed, whole
>     del    {o:"del", u:uid}
>     order  {o:"order", u:[uid...]}    every line, in order -- only on a move
>     meta   {o:"meta", m:{...}}        the header: title, artist, writers
>     parts  {o:"parts", p:[...]}       the grouped runs (Doc.parts)
>
> WHO HOLDS WHAT. A line is held by whoever's cursor or selection is on it, and
> by whoever has claimed it (a chorus, say) until they let it go. A held line
> can only be changed by its holder. An edit that would change anyone else's
> line is not partly applied: it is undone whole, here and at the host, so
> nobody is ever left with half of a merge.
>
> WHY NOTHING BUT JSON. A peer is somebody else's program. What arrives is
> checked field by field against hard limits before it becomes a single
> syllable; there is no TTML on the wire, so no XML parser ever sees a peer's
> bytes, and there is no message that names a file, a setting, the audio or the
> player. The worst a peer can do is change the lines nobody else holds.

### `song_url`

**line 257** — from the docstring, `def song_url(url) -> str:`

> A link a joiner's editor may download the song from, rebuilt from its
> bare id -- or '' for anything else.
>
> Only a YouTube video or a SoundCloud track, and never the string the
> host sent: a host is somebody else's program, and what the joiner's
> downloader is pointed at must not be theirs to choose. Everything that
> is not one of these two shapes is dropped, and the joiner searches for
> the song by name and length instead.

### `adopt`

**line 410** — from the docstring, `def adopt(shared: M.Doc, doc: M.Doc) -> None:`

> Give a line rebuilt as a new object its old uid back, if it is word
> for word and time for time the line it replaced.
>
> Some operations build every line afresh rather than change the ones
> there. Without this, each of those reads as every line deleted and made
> again -- which touches every line anyone holds, and is refused.

### `Locks`

**line 633** — from the docstring, `class Locks:`

> Who holds which line, first come first served.
>
> `presence` is where each person IS -- cursor and selection -- and moves
> with them. `claims` are lines somebody asked to keep, and stay theirs
> until they let go or leave. A line held either way by one person is not
> given to another until it is free.

### `Member.on_message`

**line 1381** — from the docstring, `def on_message(self, msg) -> dict:`

> Handle one message from the host. Returns what the window must do:
>
>     {"doc": Doc}            take this document whole (joining)
>     {"ops": [...]}          apply these to the screen and the undo
>     {"fix": [...], "why"}   my edit was refused: put these back
>     {"who": True}           people or locks changed
>     {"end": why}            the session is over
>     {}                      nothing to do
>
> Raises Bad if the host sent something no host would.

## 2026-12-24: what one person can do to the others

The host reads what every joiner sends, and every joiner reads what the host passes on, so each limit is about somebody else's afternoon.

- **Claims are only on lines that exist.** A claim on an invented uid stayed for ever, and past MAX_LINES of them the lock table was one every other editor calls wrong and leaves over.
- **A line is passed on as it was read** (`ops_in` rebuilds it), so nothing else in it reaches the others. The price: a field a later version puts on a line is not passed on by this one as host. `"p"` (song parts) is known here and is.
- **The whole lyric** goes to one person at most once every STATE_GAP. A second ask inside that is owed and sent by `tick()`, not dropped: with no edit after it, a joiner that had drifted would otherwise stay so.
- **Numbers**: JSON has whole numbers no float can hold, and `float()` raises OverflowError on them, which is not `Bad`. `_finite` answers None. The same for the keys that are people's numbers (`_pid`): "²".isdigit() is true and int("²") raises.
- Handed-over notes go on counting from the highest id. Starting at 0 again gave two notes on a line the same id, and deleting one took both.
- A note's `by` is a connection's number, given out again after a drop or a hand-over. Whoever is gone has theirs written as -1 - number until they are back (`_gone_by`), so nobody else can delete it.

`apply` and `reorder` are linear now: looking each line up by walking the document made "offset the whole song" on n lines n² for the document and again for every live undo snapshot.
