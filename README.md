# mild-lyrics
my goofy lyrics bro

Synced lyrics for whatever you're playing, a music player of its own, and an
editor to time lyrics yourself.

## Installing

**Windows**: paste this into PowerShell:

    irm https://github.com/gcoolL/mild-lyrics/releases/latest/download/install.ps1 | iex

**Linux, macOS**: paste this into a terminal:

    curl -fsSL https://github.com/gcoolL/mild-lyrics/releases/latest/download/install.sh | sh

Or download the installer on its own from the
[latest release](https://github.com/gcoolL/mild-lyrics/releases/latest):
double-click `install.cmd` on Windows, or run `sh install.sh` on Linux and
macOS. You don't need the rest of the repository. On Linux you can also open
`install.sh` from the file manager, once it is allowed to run (right-click,
Properties, Permissions, "Allow executing file as program"; browsers download
it without that). It then shows its questions and progress as windows, or
opens itself in a terminal if it can't.

The installer first asks whether you want Mild Lyrics, the TTML Editor or
both, then lists everything it can install, by what it is for, with a
checkbox for each part and each category. Untick anything you don't want.

It also asks where to put Mild Lyrics. Press Enter for the default
(`%LOCALAPPDATA%\Programs\mild-lyrics`, `~/.local/share/mild-lyrics`, or
`~/Library/Application Support/Mild Lyrics`), or type another folder. On
Windows you can also press B to browse. Each install gets its own Python
environment, and if no suitable Python is found, the installer installs one
first. It adds the apps you picked to the Start menu or app menu, and sets
Spotify's debug port through Spicetify when Spicetify is installed.

Mild Lyrics updates itself. Run the same command again to change what is
installed, to repair an install, or to pick up packages a new feature needs.
To remove it, use Settings > Apps on Windows, or on Linux and macOS:

    curl -fsSL https://github.com/gcoolL/mild-lyrics/releases/latest/download/install.sh | sh -s -- --uninstall

The separate vocal for the editor (torch and demucs, several GB) is not
installed by default. To add it, run `setup.sh --heavy` (Windows:
`setup.cmd --heavy`) from the install folder.

### From a git checkout

    ./setup.sh          # Linux, macOS
    setup.cmd           # Windows -- double-click works too

Setup installs what each feature needs, asking first, and sets Spotify's
debug port through Spicetify. `--uninstall` takes things back out, and
`--check` shows what is installed. Updates install themselves, but they never
install packages: run setup again after one to get what new features need.

## The player

- Lyrics from [Spicy Lyrics](https://github.com/Spikerko/spicy-lyrics),
  [Apple Music](https://music.apple.com) (through [lrc.red](https://lrc.red)),
  [AMLL TTML DB](https://github.com/amll-dev/amll-ttml-db),
  [Unison](https://unison.betterlyrics.org),
  [NetEase Cloud Music](https://music.163.com),
  [Kugou](https://www.kugou.com), [QQ Music](https://y.qq.com),
  [Kuwo](https://www.kuwo.cn), [lrc.red](https://lrc.red)'s model syncs,
  [LRCLIB](https://lrclib.net) and
  [Genius](https://genius.com), word by word where they have it
- Follows Spotify, browsers and other media players
- Romanisation for Japanese, Chinese, Korean, Cyrillic and Greek
- Eight lyric styles, album-colour backgrounds and a visualiser
- The song's music video behind the lyrics
- A home page: your library, search, charts, stats and suggestions
- A music player of its own: streams songs, or plays your own music
  files, with a queue and autoplay. No Spotify needed
- Song credits: who wrote, produced, played on and mixed a song, and what
  else they wrote (from Apple Music, else [MusicBrainz](https://musicbrainz.org))
- Internet radio: stations from [Radio Browser](https://www.radio-browser.info),
  with lyrics for the song a station says it is playing
- Earlier queues are remembered: go back to one where you left it
- Home shelves from your own history: on this day, and songs you played
  a lot and then forgot
- Listen along with friends, with voice chat; listeners can suggest songs
- Last.fm scrobbling and Discord status
- Mini player, system tray, and desktop lyrics: the sung line over your
  other windows
- In its own player: crossfade (fixed, or smart: fitted to how each song
  ends and the next begins) with both songs' lyrics in one column where their
  words overlap, gapless, playback speed, the song a few semitones higher or
  lower at the same speed (speed and key by [Bibby](https://github.com/runner-66/bibby)),
  volume evened out between songs, a sleep timer, and the seek bar as the song's waveform
- Sing: the vocal turned down or off in songs it plays itself, split on
  this computer by a 30 MB model (needs onnxruntime and ffmpeg); a mic
  button over the lyrics, or K, switches it and sets the level
- Pitch scoring while you sing (Shift+K): your microphone against the
  song's own vocal, line by line
- Record your take over Sing's band (Ctrl+Shift+R): saved as the mix, and
  as your voice alone
- Loop a lyric line, or any span you mark, to practise it
- Lyric games: type the missing words as they are sung, or type along
- Lyric videos: any song's lyrics exported as an mp4 in the style you use
  (needs ffmpeg)
- A stream overlay: the sung lines as a transparent page for OBS, in the
  window's font and colours
- The sung line for your status bar (waybar, polybar, tmux): `--pipe`
- A recap of your month or year, as an image to share
- Smart playlists that fill themselves from rules: plays, skips, last heard,
  liked, artist, kind of lyrics, on this computer; and, if you like, songs
  by those artists you have not played yet
- For your own music files: edit a file's title, artist, album and cover,
  find songs that are there twice, and put playlist songs back onto files
  that have moved
- Reduce motion: one switch, or as your system asks
- Playlists in from M3U or CSV files, and a backup of your library, history
  and settings
- A phone remote: scan a code to see the lyric line and control the player
- Casting to DLNA and Sonos speakers, and to Chromecasts
- A song a browser or radio gives no name for, recognised by its sound
- Plugins (see [docs/plugins](docs/plugins/README.md))

Mild Lyrics is unofficial: it is not made or endorsed by Spicy Lyrics,
and uses the [Spicy Lyrics API](https://developers.spicylyrics.org) under
its [terms](https://developers.spicylyrics.org/terms). So its syncs are
shown and never copied, saved, shared as pictures or exported, they are
credited as the API says ("source unknown" where it does not), and
nothing from it is kept more than 30 days after it was fetched.

## The TTML Editor

- Time lyrics syllable by syllable against the song's waveform
- Splits words into syllables automatically, with romanisation kept alongside
- Names the parts of the song (Verse, Chorus and so on) and saves them the way
  Apple Music does
- Separates the vocal from the song to time against (demucs, optional)
- Opens and saves TTML, and also opens and exports LRC, Enhanced LRC, ASS,
  KRC, QRC, YRC, LYS and SRT
- Beat lines on the waveform, with snapping
- Multiplayer: time one lyric together, with an invite code and voice chat

## Keys

B opens the home page, Q the queue, and Ctrl+Q quits. Every key can be
rebound in the settings drawer's Keys tab.

## Privacy

No accounts, no ads, no analytics. Nothing is looked up before you agree to which
lyric sources get what you play. What the server behind multiplayer,
listen along and plugins sees and keeps, and which services the app talks to, is
in [PRIVACY.md](PRIVACY.md).

## License

Copyright (C) 2026 gc

Mild Lyrics is free software: you can redistribute it and/or modify it under
the terms of the GNU Affero General Public License as published by the Free
Software Foundation, either version 3 of the License, or (at your option) any
later version. The full text is in `LICENSE`. This applies to every earlier
release as well, including those published before the license was added.

The exception is the code ported from applemusic-like-lyrics (AMLL) -- the
`amll` renderer's per-letter emphasis and float, and the `Spring` it moves
on, in `mild-lyrics/renderers/`. AMLL is AGPL-3.0-only, so those parts
stay version 3 only, and so does the program as a whole for as long as it
carries them. The `Spicy` renderer is a port of Spicy Lyrics, also AGPL-3.0;
Mild Lyrics is still unofficial, not made or endorsed by Spicy Lyrics.

Other speeds and keys, in the player and in the TTML editor, are the work of
[Bibby](https://github.com/runner-66/bibby), the time-stretch and pitch engine by
runner-66 (MIT License). Its libraries are in `mild-lyrics/bibby/`, unchanged.

What else it borrows, and from whom, is in `THIRD_PARTY_NOTICES.md`.
