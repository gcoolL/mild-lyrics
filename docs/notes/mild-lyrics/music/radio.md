# `mild-lyrics/music/radio.py`

## 2026-11-16 — internet radio

After Shortwave and Tauon. Home has a Radio page in the sidebar: kept
stations (Favourites), the most listened-to (Popular, Your country by the
locale's country code), and Search stations… by name. A click tunes in.
The list is the community Radio Browser one (`all.api.radio-browser.info`,
two named mirrors behind it), asked under a plain client name, and told of
each play (`/json/url/<id>`): its popularity order is made of those.

**The player.** A station is not a queue item. `RadioPlayer` has a
QMediaPlayer of its own, and `LocalOverlay.radio` puts it in front of both
the own player and the followed ones while `on_air()`:

  * tuning in stands the own player down and pauses Spotify; the own player
    starting to play takes the station off air (one sound at a time);
  * a live stream has no place to keep: pause stops the stream, play joins
    it again at now; seeks go nowhere; Next and Previous say so;
  * paused longer than `HAND_BACK` (2 s) while another player plays, that
    player is followed again, as with the own player. Only the flag is
    cleared there: readings are taken on the clock's thread;
  * not while in a listen-along: a station cannot be shared.

**The song.** Stations say what they play inside the stream (ICY: every
`icy-metaint` bytes, a length byte and that many ×16 bytes of text with
`StreamTitle='…';`). Qt does not hand those out, so the stream is played
through a loopback relay (`Hub`, `_Relay`) that asks with `Icy-MetaData: 1`,
takes the blocks out (`split_icy`) and tells the titles. One station at a
time: wrapping the next drops the last one's link. An HLS station is a
playlist, not one stream, and plays directly with no titles.

`song_of` takes "Artist - Title" and refuses the rest: adverts, links, the
station's own name, a line with no dash. Checked on three Belgian stations
2026-11-16 (bytes only, nothing played): one sent "Artist - Title", two
sent their own name or an artist alone, so those show the station as the
title and no lyrics.

A named song becomes the reading's card (`tid` by name, the station as its
album, `meta.radio`), so lyrics, the Discord line and the play log follow
as for any player.

**Timing.** A title says which song, never where in it, and arrives some
seconds off the song's start either way. So a station's lyrics are drawn
untimed (`LyricsView.radio_rough`: `build_lines` strips the times) until
the song is placed by sound: Recognise by sound (the setting, or Ctrl+R)
hears the place from Shazam, the clock is shifted onto the song
(`Clock.named["shift"]`), and the lines are rebuilt timed. With the setting
on, a station always counts as worth one ask per title; the ear's own gaps
and its rest after a 429 still hold. Line loop is refused on air.

Tests: `tests/test_radio.py` (52: rows, titles, the relay against a
stand-in station, the player with a stand-in Qt player, the overlay),
`tests/test_radio_ui.py` (15, the real window offscreen). **Not heard:** no
station was played through Qt, so whether its FFmpeg backend takes every
codec through the relay (AAC, Ogg), how long a join takes, and how the
mixer names the stream are untried.

## 2026-11-17 — "Your country" by where the connection is

The view read the country from the locale, and a locale is a language
setting: an en_GB system in Belgium listed British stations. `radio.country`
now asks where Deezer places the connection (the `/infos` answer Charts
already uses), then the time zone's country (`/etc/localtime` against
`zone.tab`; there is no table on Windows), and the locale only last. The
answer is kept for the session. The lookup runs on the view's own worker, so
the page never waits on it. Tests: test_radio 56, test_radio_ui 17.

## 2026-12-15: a station pauses the others however it starts

`RadioPlayer.play` calls `starting` (`LyricsView.station_starts`): the own player stands down, Spotify and the followed
player are paused. Before, only tuning in did it, and Spotify only over the debug port; Play on a paused station did
neither. See local_player.md, same date.

## 2026-12-25: stations were silent, for two reasons

Stations connected and sent their titles, and nothing was heard. Nothing was in the log: Qt gave no error.

**Turned down twice.** On Linux `StreamVolume` (mixer_volume.md) holds every stream of this process at the bar's
volume, and `RadioPlayer` put the bar's cubic gain on top. With the bar at 23% a station was 77 dB down instead of 38,
at 80% 12 dB instead of 6, so stations were only lost with the bar low. `RadioPlayer.share(own)` gives a station the
own player's volume, its gain (`_level`: 1 once the mixer holds the stream, 0 at 0) and its mixer, started if the station
is the first sound of the session. There is one volume now: either bar, the desktop's mixer and a mute move both.
`LocalPlayer.levelled` is the signal for it. Windows and macOS have no such mixer and keep the cubic gain.

**HLS stations never started.** Qt 6.12.1 opens a live HLS playlist, says BufferedMedia and stays at 0: 7 of 9 HLS
stations, and a local playlist as soon as its `#EXT-X-ENDLIST` is taken out (the start time does not matter). 51 of the
400 most played stations are HLS. They go through the relay too now: `ListStream` is an ffmpeg that follows the
playlist and hands it on as WAV. It opens web links only, a pause ends it, and a list with no sound in it is told as a
station that could not be played. With no ffmpeg on the computer Qt still gets the link itself, and most stay silent.
HLS stations send no ICY titles, so they show the station alone; some carry titles as timed ID3, which nothing reads yet.

Measured on a private PipeWire with a null sink: a tone station came out within 0.1 dB of what the bar says, station
first or own player first; 4 MP3/AAC stations and the 9 HLS ones all gave sound. Not heard by a person yet, and
Windows is untried. Tests: test_radio.
