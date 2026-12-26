# `mild-lyrics/music/recognise.py`

## 2026-11-15 — recognise by sound

Sources ▸ Recognise by sound, off by default. A player other than Spotify
and Mild Lyrics' own that gives no usable name for what it plays is listened
to, and Shazam's lookup names the song from ten seconds of it. The name then
goes through the ordinary lyric load, with the ISRC Shazam gave. Ctrl+R
("recognise by sound" on the Keys tab) asks by hand, with the setting on or
off.

What leaves the computer is a signature: a few kilobytes of spectrogram peak
positions, not the sound. It goes to `amp.shazam.com` in one request. The
endpoint is not a public one: the request is shaped as the Shazam app's.

### When it listens and when it asks

`LyricsView.recog_step` runs with the window's poll and decides both.

  * A name is "no use" when the player gives no title or no artist, or when
    the lyric search has finished for the name it gave and found nothing.
    The card is judged as the player said it (`Clock.raw_key`), so a song
    already recognised does not hide that.
  * While that holds and the player is playing, the mixer tap
    (`live_audio.Live`, the same one the visualiser and the music video use)
    feeds `Ear.feed`. Nothing is tapped for a card with a usable name.
  * One question per card. A stream (no length, or over 20 minutes) is asked
    again after a gap of silence, which is how its next song is noticed; a
    stream that runs songs together is only renamed by hand.
  * Never two questions within 30 s (8 s by hand), never a second try for
    the same ten seconds, and after a 429 no question by itself for 15
    minutes. A question by hand still goes.

### How the name is worn

`Clock.named` holds the answer and the card it is for. `Clock._name` rewrites
each reading that still shows that card: the id becomes `song_key` of the
recognised name, the title and artist are replaced, and `isrc` and `heard`
are added. When the player's card changes the reading passes through as it
is, and the window drops the name. Every player goes through `Clock._apply`,
so nothing is done per transport.

A stream has no time line of its own. Shazam's answer says where in the song
the sample began, so the reading's place is moved by the difference
(`shift`), and the length is cleared.

A player with a real length is moved the same way when its place is more
than 1.5 s (`OFF_BY`) from where Shazam heard the song, which is a music
video with an intro. Its length moves by the same amount, and the video's
YouTube id is dropped from the reading so the caption retiming
(`yt_retime`) does not correct a second time. The shift is one number: a
video that stops the song partway for a scene is right only up to there.
Within 1.5 s the player keeps its own place.

A match whose time or pitch skew is over 0.001 is taken as no match
(`MAX_SKEW`): wrong answers mostly carry a larger skew than right ones. That
also rejects anything played off speed.

### The signature

Written in numpy from the format SongRec documents, so no package is added:
2048-sample Hann frames every 128 samples at 16 kHz, peaks spread over
neighbouring bins and frames, kept in four bands from 250 Hz to 5.5 kHz.
Ten seconds take about 0.1 s. The tap's 22050 Hz is brought to 16 kHz by
cutting the spectrum.

Against the `shazamio_core` library on one excerpt: the header is identical,
687 peaks against its 715, 665 of them in the same frame and bin. Magnitudes
and the fine bin position differ by one unit on about half; the window was
ruled out as the cause and the rest was not found.

### Measured

2026-11-15, through the `shazamio` package: 10 s excerpts cut with ffmpeg
from 10 kept songs at 20 s in, the middle and 40 s from the end. 29
excerpts: 26 named right, 2 no match and 1 wrong answer, all three from one
song. Every right answer carried an ISRC. Median 0.5 s; the slow ones were
the package asking again by itself.

Same day, with this module's own signature and request, decoded at 22050 Hz
as the tap gives it: 3 excerpts asked 2 s apart, 3 named right, each with an
ISRC, and the offsets within a second of where the excerpt was cut. The fourth
request and every one after it got 429. That is where the 30 s gap and the
15-minute rest come from; what the limit really is was not probed.

AcoustID was not measured: it needs an application key, and it matches from
the start of a recording, not a piece from the middle.

Tested offscreen against a stand-in for Shazam (scratch test, 41 checks):
the ear's rules, the clock's overlay, a stream's place, the window's steps.
No sound was played or recorded. Not tried on a real browser tab or radio
stream.

## 2026-12-23: a quiet song under somebody talking

The user: with talking over a quieter song Shazam's own app hears it and this
one does not. Two causes, both found by mixing speech (LibriSpeech clips, a
simulated room) over songs from the library and asking Shazam.

`even(x)`, before `signature`: each time-frequency cell is divided by the
square root of the power around it (7 frames of 64 ms by 9 bins, plus half
the median power), and the sound put together again. A peak is only kept if
it is the loudest near it in time and pitch, so loud speech hid the song's
peaks for about a third of a second round every syllable. Over 8 songs, 10 s
each, the points left that are also in the clean song: speech as loud 142 ->
184, 6 dB louder 102 -> 150, 12 dB 68 -> 116, 18 dB 39 -> 88; alone 256 ->
250. It takes 0.02 s. Automatic gain, tonal masks and doing it twice were no
better. The phone has the same code (`player/EarPrint.kt`, checked against
this one by `EarPrintTest`).

`MAX_SKEW` 0.001 -> 0.0015. Right answers under speech came back with 0.0011
("Wake") and 0.0012 ("By Myself") and were thrown away. Speech with no music
in it got no answer in three tries.

Shazam answers nothing to a 20 s sample of a stretch it names from 10 s (two
songs), so a longer listen has to be a second ten seconds. A fourth question
within about 40 s is refused (429); 45 s apart was never refused. The phone
asks at 4, 10 and 20 s by hand, three a minute at most.
