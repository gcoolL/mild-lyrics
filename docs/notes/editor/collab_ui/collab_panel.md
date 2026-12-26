# `editor/collab_ui/collab_panel.py`

## 2026-12-23: a panel instead of a window

Multiplayer was a window over the lyric with everything on one page, so it was opened, used and closed again, and what happened meanwhile went unseen. The panel stands beside the lyric (`list_row` in app.py; beside the start page's card while that shows) and stays while one works.

- **Pages**: START (name, Host, or join), JOINING, ROOM (People, Chat, Notes). Chat and Notes count what is new while another tab shows.
- **People first, then the invite.** The other way round, the second person was already below the edge at a window height of 860. A row is colour, name, line, and how many of the lines they claimed are timed. Those are counted 400 ms after a change, since it walks the whole lyric.
- **The clipboard**: Host copies the invite at once, and Join fills itself with an invite that is on the clipboard, though never with one's own and never over something typed.
- Route, TURN, STUN and the passphrase are in Settings ▸ Multiplayer. Only somebody with a TURN server of their own needs them, and they took up most of the old first page. `own_turn()` still reads the old `collab_route`, so whoever had chosen TURN still has it.
- Esc in the panel gives the keyboard back to the lyric. It lets no line go; Esc in the lyric does that.
- `_Elided(text, tail)` cuts a long name but never "(you)" or "· host".
- theme.py's classic sheet had no rule for the chosen one of a row of segments, which the tabs and Offset's choice need there.
- `_clear` hides what it removes: `deleteLater` runs later, and the old row was drawn over the new one until then.

Checks: `test_collab_use.py` in the archive (parts a to d, in real editor windows), and pictures of every page in both looks and at 125% text.
