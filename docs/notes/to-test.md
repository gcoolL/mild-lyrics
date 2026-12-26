# To test

What the 2026-12-24 pass over the whole program changed that no test here can prove: it needs a real
window, a real output, another computer, Windows or a Mac. Strike a line when it has been seen to work.
What the tests do prove is in the last section, with how to run them.

## At this computer

Player
- A status bar's `--pipe` now goes to `mild-lyrics.pyw`; the old command works while `lyrics_gui.py` is there.
- Start to the tray, start again (the second hands over to the first), close, quit from the tray.
- Pause, unpause, seek, skip fast through a few songs with no lyrics, with Spotify and with the own player.
- Close Spotify and open it again while the player follows it: shuffle and repeat still show.
- Settings ▸ Font: a font that is not installed. The window says "looking for …" and never stands still.
- Paused with a visualiser on, then another cover: the visualiser takes the new colours.
- flow, amll and Spicy Lyrics once on the GPU canvas: glow, lifted words, gradients.
- The desktop strip paused for a while, then playing: it wakes at once.
- Memory use on minimal: words and halos still there after a minute.
- Forget the Genius credentials, quit: the token is in neither gui.json nor gui.json.bak.
- Credits of a Spicy Lyrics community sync: every picture shown, and no gap before the dot where one cannot be had.
- Crossfade (smart) into a downloaded song: the pill gives a real reason, not "not on disk", and the file plays.
- In a crossfade, or just before one, a click on a line of the other song, and back again before the fade is over: the sound
  goes over in a moment with no gap, cover and background within the Background fade, and nothing jumps. Also with Sing on, and with a stream.
- A song kept on disk while YouTube is refusing (bot check): it plays from the disk, also from a row that shows no length.
- Bibby by ear, against Classic (Settings ▸ Playback ▸ Player ▸ Speed and key engine; in the editor Settings ▸ Audio ▸ Speed
  engine): a loud song at 0.75x, 1.25x and three semitones away, a key with Sing on, the editor at half speed.
  Listen for crackle on the loudest parts too, which its limiter should keep away.
- The editor's scrub, on speakers and on the wireless headset: the sound stays under the pointer on slow drags, quick ones and turns,
  starts at once, never crackles, and the song goes on where it is let go. Once with "Scrubbing keeps the pitch" off, once on Windows.
- Frame rate cap at 120 on the 240 Hz screen while a stream is watched, in the player and in the editor (Frame rate cap while
  playing): even, no judder, and pausing, seeking and changing the cap live never leave it standing still.
- A video export, one cancelled halfway, one with the window closed halfway: no half file stays.
- How to open Spotify's port (first-start pages): the box appears a moment after the press.

Home page
- Once after this update: "What you play is sent to 10 services" over the lyrics or Home. No lyrics before Agree, then at once.
- Stay offline there: "Choose…" in the lyrics and Go online on Home bring it back.
- A fresh install: the same as step 3 of the setup.
- The editor on a computer where the player never asked: "Use Mild Lyrics' own server?" once at its start.
- Lists follow what is done to them at once: like, unlike, play through, add, remove, move, rename, sort,
  filter. Rows are kept between paints now, so a page that shows something old is the fault to look for.
- The song page: Use on another source, and back to automatic; the lyrics scroll there goes by time now, the
  same speed at 60 Hz as at 240 Hz.
- Offline: a song file taken away turns grey within 3 seconds.
- A song that showed a compilation (Moves Like Jagger): its own album and cover on the song page, in the queue, in Recently
  played and in the player, and still after a restart. Others follow by themselves, one every 30 s while the program runs.
- Appears on ▸ a compilation: its page opens with its songs, and one of them plays.
- Search, typed at speed: results come in Apple Music's order, and stay quick through a long title.
- Search for a title many artists have: the one by an artist played often here leads.
- Search for a line of a song: the song leads with the first answer, not seconds later.
- Search for zombae: zombAe everywhere, as on the artist's page.
- Quit while a song plays and one is coming up: the process is gone in about a second (follow.log, `quit`).
- Search Jades: the same picture as on the page, not a green cover.
- Open Jades: the latest release is deux, no Spanish or Turkish singles; the same for Ledger and Laszlo.
- Casting: stopping it with the device switched off no longer holds the window.
- A mute, output switch or enhancer start right as one song joins the next.

Sing and sound
- Sing on a song straight after another one, and one skipped during the model's first download.
- The system-wide enhancer: on, off, and quitting while it starts. The old output is the default again.

Editor
- Autosave after correcting a word and after re-timing one: both are in the file it leaves.
- "Start with the vocal view on": it was always refused when a song opened; now an unseparated song
  starts separating at once. If that is unwelcome, turn the setting off.
- An accent change recolours the line list and the sync bar.
- An ad-lib-only row: delete or drag words out of it, undo.
- Merge and split lines that have a typed reading.
- Whole-song Auto split on a Japanese, a Chinese and a Latin song.
- Double-click-drag over words in the text boxes.
- A real vocal separation from start to end.
- Find while typing on a long song; closing the window during an errand.
- Mild Lyrics from its own player to Spotify and back, with the editor open on Spotify/Mild Lyrics: title, clock and the name
  on the start page's source button follow at once. Also with Spotify opened only after the editor.
- Mild Lyrics quit and started again at once with the editor open: the dot is green again within a few seconds.
- The strip playing on the 240 Hz screen, sharp and smooth: beat lines and words crisp, no flicker, no shaking left and right.
- A click on the strip while it plays: it lands and stands until the sound is there, then only goes on. With a file and on Spotify.
- A song taken over with no timed words, Show in Mild Lyrics on: its time runs with the editor's, also after seeks on both sides.
- Draw ahead (editor, Display), a cap of "screen", playing windowed and fullscreen: `strip-frames` rows in follow.log with
  `shown` nearly all 1 and `ahead` near 1; off for a minute, the same row to compare. Tapping feels no later.
  Also at 0.75x, zoomed in and far out, and on the 60 Hz screen.
- A song in Mild Lyrics' own player with the editor open on it: it goes on in the editor at once, as loud, and scrubbing is
  heard. Once with a kept song, once with a stream; then the next song put on there, and Show in Mild Lyrics to the song's end.
- Scrubbing on Spotify: it pauses under the drag and plays on after it. A click only jumps.
- Settings ▸ Look ▸ Waveform height, dragged with the waveform and with the spectrogram on, and Spectrogram height; then Hide in Timing.

## With somebody else, or a second device

- Editor multiplayer: edits both ways, a hand-over with three people, a removed person, a note after a
  hand-over, a gap of some seconds, joining over the relay and directly.
- Listen along: locked with one listener (they move, the old invite ends); the laptop asleep for 2 minutes
  while sharing (the link comes back within about 75 s).
- Mild Connect: started offline, then online; it tries again after 5 minutes.
- Voice after joining a second room.

## Windows

- Bibby: `python mild-lyrics/doctor.py` says other speeds go through it; then an update while a song plays at another speed.
- The editor: closing during an errand; saving over a file another program holds open; building the vocal
  view again after its stem was deleted.
- A cancelled video export says so.
- doctor's shortcut under a folder with an accent or an apostrophe.
- A second player: the overlay page takes the next port.
- Discord's animated cover with the Store's Python.

## macOS

- Bibby: the doctor's line, on Apple silicon and on an Intel Mac.
- plugin_image_worker.py sets a memory limit macOS may refuse; every picture a plugin gives would then fail.
- power.py reads the power state on a thread after the first time.

## What the tests prove

The tests are in `~/mild-lyrics-archive/tests`, outside the repository. After moving code or renaming:

    python3 tools/blank_lines.py --check --skip lyric_sources.py mild-lyrics editor tools
    python3 test_names.py            # every global name is defined
    python3 test_module_names.py     # every name asked of a module or of self exists

A test that patches a name imports `whole` first: a folder then answers as the one module it was, and a patch
reaches every file that has the name. `whole` therefore hides a name a front door forgot to pass on;
test_module_names.py is the one that finds it, and must not import `whole`.
