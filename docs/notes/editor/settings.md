# `editor/settings.py`

Comments lifted out of `editor/settings.py`. Docstrings stayed in the code, and so did tool directives (`noqa`, `pragma`, the shebang).


## 2026-12-23: Multiplayer, and three kinds of text row

The Multiplayer section holds what the multiplayer window had for one's own TURN server: the switch, server, username, password, STUN servers and the passphrase. Two new kinds of row beside "text": "secret" shows dots, and "pass" has the Make one and Hide buttons (`passphrase_row`). For all three, a str as the spec is what the empty box shows. Both the drawer (glass.py) and the classic window draw them through `dress_text` and `passphrase_row`.

`mp_claim`, `mp_release` and `mp_follow` in keys.py start without a key and are in `OPTIONAL`, so nobody is told that they have none.

## module level

**line 33** — before `def sections() -> list[tuple[str, list[tuple]]]:`

> (label, key, kind, spec, default, note). A "num" spec is
> (low, high, step, decimals, suffix); a "choice" spec is the list of values.


## `SettingsDialogue.__init__`

**line 153** — before `self.resize(T.px(560), T.px(460))`

> The same size the Keys dialogue settled on, and for the same reason:
> a dialogue that sizes itself to its contents puts its Ok button off
> the bottom of a short screen.


## `SettingsDialogue._control`

**line 176** — before `w.setKeyboardTracking(False)`

> Off, so a half-typed number is not read as a setting on its way
> past: "5" is not what somebody typing "52" meant.

## 2026-10-17 — Search, and the Spectrogram setting

Both settings windows filter as you type: the drawer (glass.Drawer.find) lists
every matching row across sections under their section names; the classic
dialogue hides rows and empty tabs. A row matches when every word of the query
is in its section, label, note or choice names. Picking a section clears the
query; Esc clears it before it closes the drawer. Rows are still only defined
in `sections()`, so new ones are searchable with no extra work.

`spec_on` (Look ▸ Spectrogram) is the mixture spectrogram, kept across songs
and restarts. The Vocal ▸ Spectrogram toggle writes it too. A song opening
(`load_envelope`) builds it without taking the strip from Vocal view, and
turning Vocal view off brings it back.

## Lift — 2026-10-25

Docstrings shortened in `editor/settings.py` on 2026-10-25. The full text of each is kept here under its function's name; the line numbers are that day's, after the shortening.

### module docstring

**line 1** — the module docstring

> Everything the editor remembers about how you like it, in one window.
>
> WHY THIS EXISTS. The settings were all already here; they were just kept
> wherever the thing they affect happens to be drawn. The type scale was two
> buttons on the transport bar, the tap lag was a spin box beside them, the
> syllable rule was inside the Automatic split dialogue, and which of them were
> remembered between runs was not something the window ever said. That is fine
> for a control you reach for mid-take -- the speed and the volume stay on the
> bar, because they are part of playing the song -- and wrong for the ones you
> set once and forget, which is most of them.
>
> So: a tab per kind, a row per setting, and the same vocabulary the player's
> own menu uses -- "bool", "choice", "num", "text" -- because the two programs
> are one program to whoever is using them, and a setting that reads one way in
> the player and another way here is two things to learn.
>
> WHAT IS NOT HERE. Anything that is a measurement rather than a preference.
> The snap reach lives in What the vocal says, next to the numbers that tell
> you what to set it to; which checkpoint to run lives in the Model dialogue,
> next to what each one scored. Moving those in here would put a number in
> front of somebody with nothing to judge it by.

### `sections`

**line 49** — from the docstring, `def sections(classic: bool = True) -> list[tuple[str, list[tuple]]]:`

> The settings, in tabs. A function because two of the choice lists are
> only known once the machine has been looked at -- which hyphenation
> dictionaries are installed, and what the accents are called.
>
> `classic` is which interface is asking. The classic dialogue has an
> Interface row, because it has nowhere else to put one; the new drawer
> has the switch at its foot and says of the accent that it has none.

## 2026-12-26: Privacy

The editor asked about Mild Lyrics' own server and kept the answer, but nothing in it led to PRIVACY.md; only the player did.

- A page of its own, last in the list, with one row of the new kind `"link"`: a button and no value. It is not in `spec`, so `values()`
  and `_defaults()` never see it, and nothing is written to editor.json. Both looks draw it with `privacy_button()`.
- The server question (`widgets/server_first.py`) has "Privacy…" too. Its own `clicked` is taken off QMessageBox first, or a press would
  close the question and count as "Not now".
- The address is `our_server.PRIVACY`. Test: test_privacy_editor.

## 2026-12-26: Draw ahead (Display)

`frame_ahead`, on by itself: a frame begins before the screen's refresh and not at it, so that it is not late
(`../mild-lyrics/drawing/frame_lock.md`). A switch and not auto/on/off like the player's: it only runs where it can, on Wayland at 100 Hz and
up without a cap, and on would be the same as auto.

## 2026-12-09 — Frame rate caps (Display)

"Frame rate cap" (`fps_cap`) caps the editor's frames whenever they run
fast (dragging, preview, the second after any input); "Frame rate cap while
playing" (`fps_cap_play`) takes over while the song plays. Both are sliders
like the player's own Frame rate cap: 0-240 in 5s. 0 is shown as a word
(`ZERO_WORD`, as the player's): "screen" (no cap) for the first, "same"
(the first's) for the second. Playback uncapped with the rest capped is the
second at 240.

A first version that day used choice lists, so "same" and "screen" could
both be offered; the person expected a slider, and the player has one.

Kept on the editor (`_caps`) and re-read in apply_settings: the clock asks
before every frame, and K.config() stats the file each call. See
mild-lyrics/frame_clock.md, same date. glass.py also has a
`.before-1209fpscap` backup (the drawer's slider label).

## 2026-12-18: Words tab, renamed rows and defaults matched to the code

- "Split words as I type them" and "…only after Auto split": both now **on** by default (asked for by the user). "…only after" is greyed out while the row above it is off. Before, it switched typing splits on by itself.
- "Re-split after an edit" is renamed **"Auto split re-splits already split words"**. It was always the default for the Auto split window's "re-split words already split" box, never anything about edits. Its default here is now False, which is what the code used (the window showed True).
- "Split every word / Not just the longer ones" is renamed **"Split every copy of a word"**. It was always the default for the Split window's "apply to every … in this song" box. Its default here is now True, which is what the code used (the window showed False).
- Backup: `settings.py.before-1218split`.
