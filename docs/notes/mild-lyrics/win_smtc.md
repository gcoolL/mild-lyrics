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

## Name in the flyout (2026-12-08)

Checked on Windows. The session's AUMID is `MildLyrics.MildLyrics`, the explicit ID that
mild-lyrics.pyw sets (follow.log `smtc-own`). It is not `pythonw`. The flyout said "Unknown
app" because Windows could not resolve that ID to an app.
- First try: a `DisplayName` under `HKCU\Software\Classes\AppUserModelId\<ID>`. Not enough:
  still "Unknown app". It is still written, because notifications read it.
- What works: the Start menu shortcut carries the ID (`System.AppUserModel.ID`). Then
  `shell:AppsFolder` lists "Mild Lyrics | MildLyrics.MildLyrics", and the flyout resolves the
  ID through that. `noconsole._start_link`, on a thread at startup, gives the existing
  "<name>.lnk" the ID, or makes the shortcut if it is missing. Same for the editor. It needs pywin32.
  `IPersistFile.Load` must be given STGM_READWRITE, otherwise Save fails with Access Denied.
- The icon comes from the shortcut (pythonw's icon today). The app has no icon file of its own.

## 2026-12-15: off while the window is elsewhere

`shown`, as in mpris_player.md: a queue left paused while the window follows another player is taken off the flyout.
Starting it pauses Spotify and the followed player through `try_pause_async` (`SmtcTransport.quiet`). Neither has been
tried on Windows; both are covered by fakes in tests/test_two_players.py.
