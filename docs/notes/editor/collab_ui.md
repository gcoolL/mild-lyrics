# `editor/collab_ui.py`

## 2026-12-23: the panel, and who decides what

The dialogue is gone; `collab_panel.py` is everything one sees, and this file is the session behind it. `Controller.panel` is what `dialog` was, made on first use.

**Commit at the edge of one's lines.** The tap ended this syllable and started the next one, on somebody else's line, so the whole step was refused and the last word kept no end. `Editor.fire` now asks `holder()` first: the word still ends, and the cursor goes to `next_free()`, which is the next untimed syllable on a line claimed here, or else on any line nobody holds.

**Coming back** (`_back_in`): the host's lyric, with what was edited here put onto it and sent as an ordinary edit. If anything lost, the whole lyric as it was here goes to Recover, and the message says so. `_become` does the same for the new host in a hand-over. Reconnecting that gives up (ten minutes, `collab_net`) ends the session and keeps the lyric; before, it stayed "reconnecting", with every edit undone.

**The host leaving** ends it for everyone, so Leave and closing the window ask first (`ask_leave`, `may_close`): hand over, end it, or stay. Handing over takes a few seconds, so the window stays open until it is done and then closes by itself (`_close_after`).

**Asks** wait in `asks`, and `banner()` makes the sentence and its buttons, which the strip in the status row and the panel both show. They are not in a card over the lyric, because the GPU canvases step aside for anything drawn over them (`gpu.overlay`). `_settle_asks` drops an ask nobody waits for any more.

**Names** no longer say "via relay" on Mild Lyrics' relay, where everybody is on it. Through one's own TURN server they still say how each person is connected. The log keeps it either way (`_how`), without addresses.

## Lift — 2026-10-25

Docstrings shortened in `editor/collab_ui.py` on 2026-10-25. The full text of each is kept here under its function's name; the line numbers are that day's, after the shortening.

### module docstring

**line 1** — the module docstring

> Multiplayer in the window: the Multiplayer dialogue, the people strip, and
> the glue between the editor's document and a session.
>
> The editor knows almost nothing about any of this. It calls four things:
>
>     after_refresh()      the document may have changed: share it
>     moved()              the cursor or the selection moved: tell people
>     may_replace(what)    a whole new lyric is about to replace this one
>     leave()              the window is closing
>
> and everything else -- what to send, what came in, which lines are whose --
> is here and in collab.py.
>
> WHAT A REMOTE CHANGE TOUCHES. The document on screen, and every undo and redo
> snapshot: so that undoing rewinds YOUR work and never puts back a line
> somebody else has since changed. While a hand is mid-gesture -- a drag, a
> sweep, a word being typed -- changes that arrive wait until it lets go, so
> nothing moves under it.

## 2026-12-24: timers, and endpoints let go

- `play_timer` (four times a second) ran from the moment an editor opened, in a session or not; `drain` (every 60 ms) all through a session. The first runs only in a session now, the second only while something waits for a hand.
- An endpoint is a child of the Controller, so one that was only closed stayed until the editor did. `_retire` unwires, closes and deletes it; every way out of one goes through it, or through `_end`.
- An exception while reading a joiner's message costs that joiner the connection. It ended the session for everybody: a message whose `"t"` is a list was enough.
- Hosting is refused with a reason when the lyric is more than the protocol takes (3,000 lines, 200 letters to a syllable), and a song's outline is not sent past an hour. Both made every joiner leave with "the host sent something this editor does not understand".
- Two copies of the song are compared once per pair, told apart by holding both outlines. `id()` of an array that is gone comes back.
