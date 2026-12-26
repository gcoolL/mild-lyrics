# `mild-lyrics/sound/mixer_volume.py`

## Lift — 2026-10-25

Docstrings shortened in `mild-lyrics/mixer_volume.py` on 2026-10-25. The full text of each is kept here under its function's name; the line numbers are that day's, after the shortening.

### module docstring

**line 1** — the module docstring

> Our own player's volume, kept in the system mixer (Linux, through pactl).
>
> The bar and the desktop's per-app volume (KDE's applet, pavucontrol) are then one
> control, as Spotify's are: dragging either moves the other, and the mixer's cubic
> scale makes the low end of the bar usable. Elsewhere `gain` stands in for it.
> Notes: docs/notes/mild-lyrics/home_page.md (Volume).

## 2026-12-12: The desktop's remembered volume could undo a mute

The user reported that after several seeks in a row, Mild Lyrics sometimes
did not stay muted under the editor. In follow.log the follow
`"io": "Mild Lyrics"` (its own player) unmuted and re-muted on every pause
and play, and the window always believed it was muted.

The cause, on Linux: WirePlumber remembers this app's volume in
~/.local/state/wireplumber/stream-properties, where it was the unmuted 43%
(linear 0.078), and puts it on each new stream shortly after the stream
appears. `StreamVolume` set a new stream to `want` (0) as soon as it saw
it. When the restore landed afterwards, the `change` event fell inside
QUIET (0.4 s after our own set) and was dropped as our own. `_ours[idx]`
still said 0, so it was never set again, and Qt's gain was 1
(`_gain_one`). The stream played at 43%.

Fixes:
- A change of one of our streams inside QUIET is now ignored only when it
  is what we set. Otherwise `want` is pushed again. After QUIET, a change
  is a person's, as before (`heard`).
- local_player `_level()`: Qt's gain is 0 whenever the volume is 0, even
  while the mixer holds the volume. A mute no longer depends on the mixer
  catching each new stream. See local_player.md.

A simulation of the restore race (scratchpad test_mixer.py): the old code
left the stream at 0.43, the new code puts it back to 0, and a change by a
person after QUIET is still heard. Windows does not use this class (pactl
only), so its behaviour there is unchanged.
Backups `mixer_volume.py.before-1212mute`, `local_player.py.before-1212mute`.
