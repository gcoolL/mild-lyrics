# `mild-lyrics/system/sleep_timer.py`

## 2026-11-15 — the sleep timer

Pauses whatever is playing after 15, 30, 45 or 60 minutes, or at the end of
the song. It is set from Home ▸ Playing ▸ Sleep timer, or the tray menu's
Sleep timer submenu. The row and the tray show the time left, and so does the
queue page's header. It is never saved: a restart starts with it off.

`SleepTimer` belongs to the window and ticks four times a second while set.

  * Minutes: Mild Lyrics' own player fades out over the last `FADE` (6 s)
    and is paused. Another player (Spotify, a browser) gets PlayPause if it
    is playing, with no fade, since its volume is not ours.
  * End of song, own player: `LocalPlayer.stop_after`. The song ends, the
    next one waits cued, and `follow.log` gets `local-sleep`.
  * End of song, another player: paused when the title or artist changes,
    so a moment of the next song is heard. Nothing says when their song is
    about to end early enough to do better.

There is no "end of queue": with autoplay on the queue never ends.

Tested against a fake clock and player (scratch test), and the row and tray
menu in the real window offscreen. Not tried by ear.
