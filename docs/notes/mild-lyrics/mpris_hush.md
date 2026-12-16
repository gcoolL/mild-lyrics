# mpris_hush.py

## Why: 2026-12-15

Told to pause over the bus, Spotify (1.3.12, Linux) plays on for 0.26 s and then says Paused (33 recorded pauses). Asked for by the user: a pause that is silent at once. Setting: Lyrics ▸ Timing ▸ **Instant pause** (`instant_pause`, default on, Linux only, `--no-instant-pause`).

Its volume acts within a block: at the end of nine recordings the bench sent Pause and then volume 0, and the silence began there, not 0.27 s later. It cuts in one step, no fade.

## How

`Clock.command("PlayPause")` → `_pause_quietly` → `MprisTransport.pause_now`, which the reading carries (`got["pause_now"]`, so it is there only where the last reading was Spotify's over the bus):

1. `sounds_here()`: pactl, ~15 ms. Spotify says Playing while it plays on a phone (Spotify Connect) too, with its own stream corked; its volume is the phone's then. Not here, or not known: an ordinary pause.
2. Volume 0, `Pause`. The clock is Paused there and then; `_still_quiet` leaves out readings until Spotify is paused and back in place.
3. At its Paused signal: `SetPosition` to where it was pressed, `TAIL` 50 ms, the volume back. All of it while paused, so unheard. At volume 0 for ~0.32 s in all.

The next play is one after a move while paused: its sound takes ~85 ms, against 15 for an ordinary resume (editor: `START_MOVED`).

Ordinary pauses: volume 0 already (the user's, or ours for the editor's own file), while a seek's sound is waited for, in a song's last 2 s.

Meanwhile: a second press puts the volume back and sends `Play` (it still says Playing, so PlayPause would be a guess); a seek keeps its own place; a volume set is the one put back; readings show the old volume, not 0.

The volume always comes back: after `MOST` 1 s without a Paused; `finish()` before `os._exit`; and `spotify-hushed.json` in the cache folder, written before and removed after, for a crash (`left_over`, only if Spotify is still at 0).

The editor sends its pause through a running Mild Lyrics that does this (`hush` in the link's state), so only one of the two has the volume in hand; alone it does it itself.

## Checked

tests/test_editor_clock.py (`InstantPause`, `InstantPauseFromTheEditor`), and the real app against a stand-in Spotify on a private bus: volume at 0 ~19 ms after the press. **Not yet with the real Spotify**: the user was listening. follow.log: `clock-hushed` (pos, took).
