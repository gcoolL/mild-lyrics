# take.py

## 2026-12-22: a take over Sing's band

The red button beside the Sing pill, or Ctrl+Shift+R. Off until pressed; the microphone is open only while it records. Saved in the folder beside the downloads (`Mild Lyrics takes`), as two FLACs: the mix, and the voice alone. No file is written over.

**Only the microphone is recorded.** The band is made again from the song, so it is as clean as the song is. What is kept is the voice with, for each block, where the song was (`position - _out_lag`), and per 0.1 s the vocal level and the key heard. A pause or a jump starts another run; a part sung again stands over the first.

**Placing the voice.** A block arrives up to some 10 ms after it was heard, so its own time is not used: a run is placed by the median of all its readings. From 20 s on a line is fitted to 5 s medians, which follows a microphone whose clock differs from the output's (300 ppm is found; at most 500 is believed).

**The rest of the lag** (the microphone's own, a Bluetooth headset's) is not told by anything, so it is read off the singing: the shift, -50 to 400 ms, at which most notes agree with the song's vocal. Not clear means none is applied. "Your take: voice timing" adds to it by hand.

**Level.** The voice is brought to the loudness of the song's own vocal there, times "Your take: voice level". The voice alone is not levelled to it, only peaked at 0.78.

The last take is held for 15 minutes for "Mix again" (it holds the song, about 100 MB). Closing Mild Lyrics while recording saves the take first.

Limits: without headphones the song is in the voice too; nothing takes it out. Songs other players play have no band, so they are refused.

Tests: test_take.py (made-up singing), test_take_ui.py (a stand-in microphone). A real microphone has not been through it.
