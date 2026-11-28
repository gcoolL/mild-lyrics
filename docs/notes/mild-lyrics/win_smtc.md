# win_smtc: the local player in Windows' media controls

2026-11-23. The Windows side of `mpris_player.py`. While the local player has a queue,
Windows' media flyout (the media-key and volume pop-up) and Quick Settings show the
song, cover, play/pause, next/previous and the timeline. Seeks from Windows reach the player.

## How

- A silent `Windows.Media.Playback.MediaPlayer` with its `CommandManager` turned off is
  what gives an unpackaged desktop process its `SystemMediaTransportControls`. We fill in the
  display updater, the status and the timeline ourselves. Nothing plays through it.
  The other way in is `ISystemMediaTransportControlsInterop::GetForWindow`, which is raw COM
  through ctypes plus wrapping a raw pointer into the projection. That is two unverified steps
  instead of one, so it was not used.
- Every WinRT call runs on `_WINRT`, lyrics_gui's one WinRT thread
  (see lyrics_gui.md "Windows freeze at startup"). The GUI thread only builds a plain state
  dict. A `mild-smtc` sender thread passes the latest state to `_WINRT.call`, so a slow
  media service never blocks the window, and states queued while one is in flight merge into one.
- Button and seek events arrive on a Windows thread-pool thread. The handlers read one value
  and emit a Qt signal, and the GUI thread acts on it.
- The timeline is sent on a jump (more than 0.75s off the expected position), on a
  status, track or length change, and every 5s while playing.
- Covers: Windows fetches http(s) covers itself (`create_from_uri`). A local file's bytes
  are copied into an `InMemoryRandomAccessStream`.
- The window must never follow its own session. After the first title is published,
  `_own_keys` lists Windows' sessions and records the AUMID of the one with our title in
  `OWN_KEYS` (logged as `smtc smtc-own aumid=…` in follow.log). It retries up to 5 times if
  the session is not listed yet. If two sessions carry the same title, it keeps only the one
  named after our exe. The exe's own stem (`pythonw`) is in `OWN_KEYS` too.
  `SmtcTransport._live` skips both.
- On any failure it logs `smtc-off`, closes the session and stays off for that run. It is turned
  off the same way as MPRIS: `MILD_NO_MPRIS`, `--no-persist`, fixtures.
- Package: `winrt-Windows.Media.Playback`, added to the setup's Windows media row.

## Unverified

Written while the laptop was offline. Not yet checked on Windows:
- whether the flyout appears, and under what name and icon (an unpackaged
  python process may show as "Python"). If it does, the fix is an AppUserModelID plus a
  Start-menu shortcut that carries it. Not done: that would be a second guess stacked on this one.
- which AUMID Windows reports for our session (follow.log `smtc-own` will say).
- the timedelta form of TimeSpan on winsdk (winrt takes timedelta).
