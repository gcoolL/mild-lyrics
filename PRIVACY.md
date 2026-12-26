# Privacy

*Last changed: 25 December 2026*

Mild Lyrics has no accounts, no ads and no analytics, and nothing about you is
sold. Your library, listening history and settings stay on your computer or phone.

This page is for Mild Lyrics on the computer and for the Android app. Where they
differ, it says so.

Some features need a small server. This page says what that server sees, what it
keeps and for how long.

**Up to version 1.2.5.1, Mild Lyrics does not ask first.** Those versions contact
the lyric sources, this server, Shazam and Discord without the questions described
here, have no switch for the server, and can use a source that is switched off when
they combine lyrics. Later versions do as this page says.

**The Android app does not ask first either, up to version 1.0.01.** Those versions
contact the lyric sources, this server and Shazam without the questions, and have no
switch for the server.

**Who runs it:** gc, the author of Mild Lyrics. Contact: **gcoolltm@gmail.com**

## The server

It is a Cloudflare Worker (`raspy-snowflake-c23c.gcoolltm.workers.dev`). Its code
is published with each version of Mild Lyrics, in
[the project's repository](https://github.com/gcoolL/mild-lyrics). Like any server,
it receives your IP address with each request. Its own code never stores that
address, and the Worker's own logs are off.

**Cloudflare does record requests.** It keeps a traffic record for everything it
hosts, which cannot be switched off, and the author can see it. For each request
it can show your IP address, the time and the page asked for, such as a plugin's
name, a room's random number or the code of an album's animated cover, but not
what was sent. Cloudflare keeps it for
[at least 31 days](https://developers.cloudflare.com/observability/logs/datasets/#sampled-analytics-datasets).
The author looks at it only to find faults or abuse.

Mild Lyrics asks before it uses this server. **Settings ▸ Updates ▸ Mild Lyrics'
server** switches it off again, for the TTML Editor too. The switch is in the same
place on Android, where only Listen along and Mild Connect away from home use the
server.

| Feature | What the server handles | Kept |
| --- | --- | --- |
| Downloading a plugin | A scrambled form of your IP address with the plugin's name, so one person counts once a day | Until 00:00 UTC |
| Changing the shared splits | The word and its split, which are public and carry no author. A scrambled IP address with how many changes you made, to stop flooding | The splits: until someone changes them. The rest: until 00:00 UTC |
| Submitting a plugin | The zip you send, read by the author for review. A scrambled IP address, to limit uploads | The zip: up to 30 days, or for as long as the plugin is listed. The rest: until 00:00 UTC |
| Multiplayer, listen along, phone remote, Mild Connect | Encrypted messages it passes on and cannot read, a random room or device number, and who is connected right now | Until you disconnect, or the room empties |
| Voice chat | Encrypted sound it passes on and cannot hear | Not kept |
| Animated covers for Discord | The album's cover as a GIF, and nothing about who sent it | Until removed |
| The phone remote's font | The font's name. The server fetches it from Google for you, so Google does not see your phone | Not kept |

"Scrambled" means hashed with a random key. The key is made new each day and
deleted together with the hashes at 00:00 UTC. Cloudflare can restore this
storage to an earlier point for up to 30 days; that exists for repairs after a
fault, and is not used to look anybody up.

## Voice chat

- You are asked before you join, and your microphone is asked for separately.
- Sound is sent only while you speak. The key is known only to the people in the
  session, so neither the author nor Cloudflare can listen in.
- The server can see that data is passing, when, and how much.
- Mild Lyrics does not record it. The others in the session hear you and see the
  name you chose, and nothing can stop them recording on their own computer.
- The others do not see your IP address when the session runs through this
  server. If a host uses a relay of their own instead, that relay, and possibly
  the others in the session, can see it.

## Why, and who else is involved

The server uses this data to run the feature you asked for, and to count
downloads fairly and stop abuse. Under the GDPR, the legal basis is your *consent*
for the features, which you can take back with the switch above, and *legitimate
interest* for the counting and the limits.

[Cloudflare](https://www.cloudflare.com/privacypolicy/) hosts the server and
handles the traffic, possibly outside the EU. Its traffic record is described
under [The server](#the-server), and it may keep other network records under its
own policy.

## Other services the app talks to

To find lyrics, covers and music, the app contacts other services directly from
your computer or phone. They see your IP address and what was asked for, such as a song's
name, and their own policies apply.

Before the first lookup, Mild Lyrics lists the lyric sources and asks if you agree
to what they get. Nothing is looked up until you do, and **Stay offline** is an
answer as well. **Settings ▸ Sources** (on Android, **Settings ▸ Lyrics ▸ Sources**)
changes it later. A source that is switched off is not used unless you ask for it
yourself, for example by comparing sources on a song's page.

Each source that is on can tell from this what you listen to and when. They are run
by others, some of them in China (NetEase, QQ Music, Kugou and Kuwo), and the author
of Mild Lyrics cannot see or delete what they keep.

Depending on your settings, these services include:

- **lyrics:** the sources listed in the [README](README.md#the-player), and Genius.
  They get the title, artist, album and length (or the Spotify ID) of the song you
  play and of the next few in your queue
- **music, covers and matching songs:** Spotify, Apple, Deezer, YouTube,
  SoundCloud, MusicBrainz and others. The phone remote also loads covers straight
  from these
- **Recognise by sound:** Shazam, which gets a fingerprint of the sound, not a
  recording. You are asked before its first use. The Android app listens with the
  phone's microphone
- **if you turn them on:** Discord (what you play, on your profile; you are asked
  first; not on Android) and Last.fm (what you play, on your profile).
  Last.fm is also asked for the song's page, to find the spelling most people use.
  **Settings ▸ Last.fm** (on Android, **Settings ▸ Accounts**) turns that off
- **fonts, updates and extra parts:** Google Fonts, Fontsource, Fontshare, GitHub
  and PyPI

Plugins are made by other people and can contact services of their own.

## Only on Android

- **Microphone:** used for Recognise by sound, after you agree to it. The recording
  is not saved and stays on the phone. Android asks for the same permission when the
  visualiser reacts to another app's music. That sound is only used to draw, and is
  not saved or sent.
- **Notification access:** Android requires it to see which song another app is
  playing, and to control that app. Mild Lyrics does not read your notifications.
- **Spotify login:** optional, and not needed for lyrics. You log in on Spotify's own
  page, so the app never sees your password. The key it gets stays on the phone and is
  sent only to Spotify, until you log out in Settings. Backups saved in the app leave
  it out, but those from versions up to 1.0.01 have it in them: do not share those.
- **Android's own backup:** if it is on, Android can copy the app's data, including
  settings, history and logins, to your Google account or to a new phone. You can turn
  this off in Android's settings. The author does not receive it.
- **Google Play services:** scans the QR code when you pair a device, and finds
  Chromecasts. Google's own policy applies to it.

## Getting something deleted

The only thing the server itself keeps that can say who you are is a **plugin you
submitted**: its files, and any name or link you put in it. To have it corrected
or deleted, write to the address above with the plugin's name.

There are no accounts, scrambled addresses are gone at 00:00 UTC, and shared
splits and covers do not say who sent them. Cloudflare's traffic record does hold
IP addresses. The author cannot delete from it; it expires by itself.

You can also ask what is held about you, object to its use, or complain to your
country's data protection authority.

## Changes

Changes to this page are listed in its
[history on GitHub](https://github.com/gcoolL/mild-lyrics/commits/main/PRIVACY.md).
