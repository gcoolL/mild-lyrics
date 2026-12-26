# `editor/widgets/glass.py`

## 2026-12-23: the wheel scrolls past a page's controls

Qt's sliders, number boxes and dropdowns take the wheel wherever the pointer happens to be, so scrolling a page of settings changed whichever control came by underneath, and saved it. Number boxes and dropdowns took the keyboard focus as well, so the next arrow key changed them too.

`scroll_past(root)` puts a filter on each of them that leaves the wheel unaccepted, so Qt hands it on to the scroll area, and turns WheelFocus into StrongFocus. It is on both settings windows, the Splits page, the multiplayer panel's People page and the start page's source box. The wheel does nothing to these controls even when they have the focus, because somebody who just clicked one and scrolls on is the same accident.

Not on the transport: nothing scrolls there, and the wheel over the volume is meant (`VolumeStrip`). A new scrolling page with controls needs the call. Test: `test_wheel_settings.py` in the archive, which turns the wheel over every control of every page.

## Lift — 2026-10-25

Docstrings shortened in `editor/glass.py` on 2026-10-25. The full text of each is kept here under its function's name; the line numbers are that day's, after the shortening.

### module docstring

**line 1** — the module docstring

> The pieces the new interface is built from.
>
> The new look is the player's, carried over: the album colours blurred behind
> everything, panes of dark glass over them, white ink, and one control per
> kind of choice -- a switch for on/off, side-by-side buttons for a short list,
> a ▾ list for a long one, a slider for a number, a labelled button for
> something that happens once. These are those controls, and the drawer the
> settings and the keys live in.
>
> The classic look keeps the ribbon, the transport as it was and the dialogues;
> nothing here is used by it except the Switch, which draws as the ordinary
> check box it replaces whenever the classic palette is on.

### `Wrap`

**line 25** — from the docstring, `class Wrap(QLayout):`

> A row of controls that goes onto a second row when the window is
> narrower than the row, instead of holding the window that wide.
>
> A box layout's minimum width is a hard floor under the window: the
> toolbar and the transport, one row each, held the editor at 1741px
> wide in the new look -- wider than a laptop's screen. Here the floor is
> the widest RUN: an item added with `glue` stays on the row of the one
> before it, so a slider keeps its label and its readout, and the breaks
> fall only between runs. A run added with `right` goes to the right end
> of whatever row it lands on, as a stretch before it would put it.

### `Backdrop`

**line 174** — from the docstring, `class Backdrop(QWidget):`

> The window's floor: the album colours, blurred and dimmed.
>
> Painted rather than a picture, and cheap: four soft radial washes on a
> dark ground and a dim over them, the way the player's own "art" wall
> looks when the cover behind it is out of focus. `colours` can be handed
> the cover's palette; without one it uses the player's default wash.

### `Drawer`

**line 474** — from the docstring, `class Drawer(QFrame):`

> Settings and keys, in a panel that slides in from the right.
>
> The same two things the classic interface opens as dialogues, drawn the way
> the player draws its own: a tab per section down the left, a row per
> setting, and the control for each one right there -- nothing to OK. A
> change is kept the moment it is made and put on screen with it.

## 2026-12-13: Wrap keeps its heightForWidth until invalidate

Qt asked the same width several times in one layout pass, and each answer was a full packing (`_place`). Answers are now kept per width in `_hfw` and dropped in `invalidate()`, which Qt calls on any change to an item's size, visibility or the margins. One label text change went from 12 packings to about 6. Backup: `glass.py.before-1213relayout`. This is shared code, so it must go to Windows.

## 2026-12-24: the backdrop is a kept picture

Everything over it is see-through, so Qt repaints the piece under each clock and
each waveform frame, and that meant four window-wide radial gradients every time.
Painted once per size, scale and colours now. A full repaint at 1340x880, offscreen:
2.41 to 0.22 ms at 100%, 4.03 to 0.96 at 125%, 11.53 to 2.91 at 200%. The same
pixels at all three, at two sizes.

`rich_menu` builds a menu per opening as a child of a widget that stays; it is let
go when it hides.
