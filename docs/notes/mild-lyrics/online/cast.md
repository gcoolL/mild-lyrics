# `mild-lyrics/online/cast.py`

## 2026-11-15 — casting to a speaker or TV

Home ▸ Playing ▸ Play on looks for devices and asks which one plays: this
computer, a DLNA/UPnP renderer (Sonos speaks it too), or a Chromecast. It is
for Mild Lyrics' own player only; Spotify and the rest have their own.

**Nothing here has been run against a real device.** It was tested against a
stand-in renderer written for the purpose and a fake Chromecast object, which
proves the logic and not the devices. Expect quirks on first contact:
`follow.log` has `local-cast`, `local-cast-end`, `cast-error` and `cast-skip`
rows for that.

How it fits the player. `CastPlayer` and `CastOut` answer the calls and
signals `LocalPlayer` makes on `QMediaPlayer` and `QAudioOutput`, from the
device. `LocalPlayer.cast_to` swaps them in as `self.player` and `self.out`
(`_swap_player`), so the queue, autoplay, the end of a song, a stream's
stale link, seeks held until heard and the sleep timer all work as they do
here. `cast_stop` swaps back, at the place the device was. A device that
stops answering (12 polls, or any command) hands the song back here, paused,
and says so.

What the device plays from. It has to fetch the song itself, so `Lan` is an
HTTP server on this computer's LAN address, started when casting starts and
closed when it ends. A song is reachable only under an unguessable name made
for it (`secrets.token_urlsafe(18)`), the last four are kept, and it serves a
local file by ranges or passes the loopback stream relay's link through. The
real stream link never leaves this computer.

Where the song is. A Chromecast reports milliseconds (`exact`), and the
words stay word-timed. A DLNA renderer's `RelTime` is whole seconds, so the
true place is somewhere in the second above what it says. `CastPlayer` keeps
the largest (reported minus elapsed) it has seen since the last seek, which
closes in on the true place to about the poll interval (250 ms). Against the
stand-in the words were within 0.4 s. That is line timing, not syllable
timing, and the row and the note say "lyrics by the line".

While casting: the bar's volume is the device's own volume (never full
because the desktop mixer holds ours), Even out volume still cuts, speed is
1x, there is no crossfade or gapless, and the visualiser does not tap the
sound. A stop made on the device part-way through a song is a pause here,
not the end of the song.

DLNA is done with sockets alone: an SSDP search for
`MediaRenderer:1`, the device's description for its AVTransport and
RenderingControl addresses, and SOAP for SetAVTransportURI (with DIDL-Lite
for the name, artist and cover), Play, Pause, Stop, Seek, SetVolume,
GetTransportInfo and GetPositionInfo. Chromecast goes through the optional
`pychromecast` (a setup item); without it only DLNA devices are found, and
the note says so. The search runs on a thread and sends one multicast packet
on the local network when you press the row, never by itself.

Tested: the stand-in renderer on loopback found by search; the LAN server's
ranges, pass-through, a guessed name and an expired one; with the real
`LocalPlayer`, a cast carried on from 2 s, the device fetched the file, got
its name and cover, volume 40 for a bar at 0.4, seek, pause, play, the next
song at the end, the hand-back, and a device that went away; the row and the
chooser in the offscreen window with silent players.
