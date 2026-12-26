# `mild-lyrics/online/shared_tls.py`

## 2026-12-08: one TLS context, not one per connection

Ten quick skips dropped the frame rate to ~20. py-spy on the player over the burst (22 s, 100 Hz,
`--gil`): 789 of 1791 samples holding the GIL -- 44%, ~8 s -- were in
`ssl._load_windows_store_certs`, every one from urllib -> http.client.HTTPSConnection ->
ssl.create_default_context. urlopen hands http.client no context, so each HTTPS connection made
a new one, and on Windows that reads and parses the certificate store: 17-19 ms with the GIL held,
a whole frame, dozens of times per song change.

`install()` (called at the top of lyrics_gui) points `ssl._create_default_https_context` at one
context built once. Same checks: checked locally with a self-signed HTTPS server -- refused by the
default and by the shared context alike, a wrong hostname refused, 16 threads at once fine; 1000
asks 0.13 ms. ALPN and post-handshake auth (all http.client sets per connection) are set once and
a repeat ignored, so no thread changes the context under another's handshake. Not covered: code
that builds its own context (yt-dlp's in-process extractor makes one per YoutubeDL).

Also seen in the same skip burst (changed the same day, see live_audio.md and local_align.md): the whole-song analysis
(`live_audio.whole` -> ffmpeg) and the stream search (`local_align.find`, up to 3 yt-dlp
programs at once, each a venv stub + python + conhost) are not cancelled when the song changes
again, so ten skips leave ~6 ffmpeg and several yt-dlp runs going for up to 9 s.
