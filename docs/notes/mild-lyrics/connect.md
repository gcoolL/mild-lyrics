# connect.py — Mild Connect

## 2026-11-24 — built: one player across paired phones and computers

Settings ▸ Other devices ▸ **Mild Connect** (`home_connect`, a menu). Pair once by
a key both devices keep (`ml-connect:<43 chars>`, shown as a QR code to scan with
the phone, or copied). Then one device plays and the others show its song, place,
lyrics and queue. Any of them can pause, skip or seek it, move the playing to
another device ("Play on …"), or take it over ("Play here"). Disconnect keeps the
key, so Connect joins the same devices again. Forget drops it.

The phone side is `~/mild-lyrics-android/android/core/connect` (the protocol,
JVM-tested) plus `app/.../ConnectHost.kt` and `ConnectUi.kt`.

### Keys and sealing
- The key is 32 random bytes. Sealing uses `listen_along.seal` with
  `kind=b"connect"` (person `ml-connect-…`, so a listen-along key never opens a
  Connect message). `_derive`, `seal`, `unseal` and `room_of` gained that
  parameter, with listen along's as the default.
- The phone's own BLAKE2b and sealing match Python byte for byte: core/connect
  SealTest, with vectors made by these functions.
- `config/connect.json` holds the key, this device's 8-byte id, its name, on/off,
  "over the internet" and the devices seen. It is not part of the settings copy
  to the phone.

### Local network first
- Every 3 s, a beacon on UDP 45261: `MLC1` + 8-byte tag (`derive("lan")`) +
  sealed `{d, p (TCP port), n, k, w}`. A new peer is answered by unicast at once.
- Then one TCP link per pair (the lower id dials), with frames of
  `length | sealed json`. Each side's `hi` carries a fresh challenge. Every later
  frame names the other side's challenge and counts up, so a frame from another
  link, or replayed, is dropped.
- A ping every 4 s gives the clock offset (shortest of 8 round trips). Silence
  for 12 s drops the link.
- On the phone, a Wi-Fi multicast lock is held while Connect is on, and beacons
  go to every interface's broadcast address and 255.255.255.255.
- A host firewall must let in UDP 45261 and the TCP port (random). Otherwise
  the Worker carries it, when "over the internet" is on.

### The Worker (only for peers the network does not reach)
- `Connect` Durable Object at `/connect/<room>?d=<id>` (binding `CONNECTS`,
  migration `v5`). Every device is equal: each message goes to all the others.
- A message is one plain byte (1 = a state, kept in the socket's attachment for
  whoever joins next; 0 = passed on once) followed by the sealed bytes.
- Limits: 8 devices, 60 messages a minute each (4029 past that), 48 KB per
  message. It answers "t" with the room's time, and every join or leave tells
  everyone the count.
- Each message carries `rt` (room time) and `w` (the sender's wall clock).
  Anything other than a state more than 30 s off the room's time is dropped, as
  is a nonce seen before.
- Sent there only when some peer is not on the LAN. Nothing periodic: a state
  goes on a change, 50 messages a minute at most.
- Deployed 2026-11-24 as version a4fd3cc7 (adds the v5 migration and the `/c`
  pairing page). Checked against the live Worker: the phone's session and this
  connect.py with no LAN between them, the whole scenario (state, lyrics with
  their source, commands, takeover both ways).

### The session
- Messages: `hi`, `st` (state, from the playing device only), `lyr` (the song's
  lyrics as TTML, deflated), `que` (the next 30), `cmd`
  (toggle/play/pause/next/prev/seek/vol/jump/rows), `hand` (rows + place:
  "play this from here"), `take` (ask the playing device to hand over to `x`),
  `bye`.
- **Who plays:** the device whose own player last started. A device that starts
  playing claims it (`since`), and one that hears a later claim pauses (Spotify's
  rule).
- **Here, while the phone plays:** `plugin:connect` is a virtual player
  (`plugins.VIRTUAL`) that the window pins and follows like a plugin's. Its
  reading runs on from the state's place at the state's time, converted by the
  clock offset. Play/pause, seek and volume go to it as `cmd`. The lyrics are the
  phone's (`on_lyrics` prefers `lyrics_for(tid)`), so both show the same copy,
  edits and the chosen source included.
- **Handing over:** rows carry names, length, yt/sp/isrc ids and an https cover.
  The receiver plays its own file by ISRC or name, then the device's own file
  over the LAN (`url`, served by cast.py's server or the phone's LanServer),
  then the stream (yt id, else by name). It seeks to the place once the song
  plays.
- Bug found on the way: `BackupTransport._io` ignored `pin_side`, so a pause or
  seek for a pinned backup-side player (plugin players too) could go to Spotify
  instead. It now goes to the pinned side.

### Tests
- core/connect (JVM): seal goldens; two phone sessions on loopback (pair, state,
  lyrics, queue, commands, takeover, disconnect and reconnect, foreign key
  refused).
- InteropTest: the phone's session against this connect.py, driven by a fake
  window (scratch `pc_peer.py`). Over the LAN, and over a local
  `wrangler dev --port 8799` with no LAN (`MILD_PC_CLOUD`). Both passed: PC
  plays, the phone sees the song, place, queue and lyrics; the phone pauses it;
  takes it over at the right place; the PC skips the phone; the phone hands it
  back; the phone's lyrics shown on the PC.
- `~/mild-lyrics-archive/tests/test_connect_window.py`: the real window
  offscreen with a pretend phone. 15 ok.
- Tried live between this computer and the real phone.

## 2026-11-24 — the QR code opens the app; lyrics keep their source

- **QR scanned with the camera only showed text.** The code is now a link,
  `<Worker>/c#<code>`, and the code never reaches the Worker. The page sends
  Android to `intent://connect/<code>#Intent;scheme=mild-lyrics;…`. The phone
  app takes `mild-lyrics://connect/…` (and `https://…/c`), asks "Pair with
  Mild Connect?", then pairs. `read_code`/`Code.read` take all three forms.
- **The other device's lyrics named no proper source.** TTML carries no
  `_source`, `_via`, `SongWriters` or maker, and the PC had filed the phone's
  display label where a source id belongs. `lyr` now carries `meta`: the
  document's own fields besides its lines, at most 4000 characters each. The
  receiver merges them back, so both credit the copy the same way. InteropTest
  checks both directions.

## 2026-11-24 — the previous song's lyrics, the wrong version, no Spotify

- **The phone showed the previous song's lyrics.** A state's `k` came from the
  own player's current row, the lyrics from the window's `body`. Right after a
  skip or a claim, the row is already the new song while the body is still the
  old one's, so the old lyrics went out under the new song's key (follow.log
  21:22:07: claim and tid-change on the same tick). Now `k` is the window's own
  tid, and lyrics go only when the body's `_origin` is that tid. The phone
  likewise sends under its reading's tid, and files what it receives under the
  sender's song only (`tidOf(p)`), never under whatever its screen followed a
  moment before.
- **The wrong version (a song "feat. Ado").** The state named the song by the
  queue row's own words, without the feature or a Spotify id, so the phone
  looked up another version. The state and the first handed row now carry the
  window's identified card (title, artist, album, cover) and its Spotify id.
  The phone follows the song by that id (`Playing.spotify`) when there is one,
  so its own lookup asks Spicy Lyrics for the very track. The PC does the same
  for a phone's id (`remote_tid`).
- **With Spotify closed, the PC could not follow the phone at all.** The session
  transport exists only while Spotify is on the bus (or any player, with
  any_player), and plugin players, Connect's too, were read only through it.
  `LocalOverlay` now reads and steers Connect's device itself while it is
  pinned (`_remote`, `Connect.transport_reading`), in front of everything.
  Plugin players still need the session transport.

## 2026-11-24 — the device picker is drawn, not a QMenu

`connect_popup.py`: a frameless `Qt.Popup` painted in the home page's look
(dark panel, cover-accent tile on the device that plays, Lucide icons, a
switch for "Also over the internet"), so it no longer takes the desktop's menu
style. It rebuilds on `Connect.changed` while open, so devices appear as they
are found. The switch flips in place; every other row closes it and runs its
action on the next turn, so dialogs never open under a popup. It opens below
the pointer, or above it when the screen has no room (the toolbar sits low).
Wayland gives popups no shadow, so it draws its own in a 16 px margin.

## 2026-11-24 — a song picked here plays there; the phone's cover

- **Picking a song while the other device played started it here.** It now
  changes the song on the playing device, as Spotify Connect does. On the PC,
  `Home.play_stream` (every way of playing a song in Mild Lyrics) asks
  `Connect.play_there` first. On the phone, `Queue.play`/`playList` ask
  `Queue.elsewhere`. Both send `cmd rows` with the picked song and what follows
  it (local files served over the LAN). A song handed over to this device still
  plays here (`_here` / `playList(here = true)`). Tested in
  test_connect_window (18 ok) and SessionTest.
- **The phone kept the last song's cover while the PC played.** Cover.kt took
  the followed session's bitmap first, and that session is the phone's own
  paused player. As for a song heard around the phone, a "Mild Lyrics on …"
  reading uses only the cover URL sent with the state.
- Skip glyphs on the phone are centred by weight (one unit toward the tips), so
  the round press highlight looks centred around them.

## 2026-11-24 — every cut of a song handed over played one file

Picking "Take Me to the Beach" (Ado, Baker Boy, Jungeli, the solo) on the phone
while the PC played sent each pick to the PC, which played its own file of the
Ado single every time (one tid, ef271f…, in follow.log). `_play_rows` takes a
file here by name first (`Home.here_track`), and those names drop
"(feat. X)". A file by name now counts only when it credits the same people
(`same_credits`: stream_source's `_credits` | `_feat_credits`, as release_of
tells a guest's single apart). Otherwise the row's own YouTube id plays. The
phone's lookup by name (`Station.sameSong`) got release_of's guest ranking the
same day.

## 2026-11-24 — handing over switched the cut; songs only the PC has skipped

- **The cut changed on a handover.** Each side named the song by its card or by
  a Spotify id matched by name (the phone's own reading tid, the PC's
  `spotify_match`). Either can be another cut, which the other device then
  played. Now the recording playing decides: the PC uses its card only when it
  credits the same people as the row playing (`_card_is`), a row with a YouTube
  id plays that id and never a Spotify uri (`_play_rows`), and the phone sends
  no Spotify id beside a YouTube one. A file by name (PC `here_track`, phone
  `trackForRow`/`trackFor`) stands in only with the same credits.
- **Songs only the PC had skipped on the phone.** They are served from cast.py's
  server as `http://<LAN ip>:<port>/c/<token>`, and Android refuses cleartext
  http to its HTTP stacks (no network security config), so each failed to open
  and the player went on to the next. The player's sources now go through
  `LanHttp`: http to a literal private IPv4 address is read over a plain socket
  with a byte range. Nothing else changes, and the app still allows no
  cleartext anywhere else. Also cast's server kept only the newest 4 links
  (`KEEP`), enough for casting one song; Connect's own instance keeps 300.
  Checked from the phone with its curl: a Range request to the PC's server
  answered 206 with the right length.

## 2026-11-24 — handovers that did not take; fewer YouTube asks

- **"Play on PC" sometimes left the phone playing.** Two causes:
  - After handing over (or being told to stand down), a device set
    `was_playing` false. Its next look at its own player, still saying
    "playing" until the pause landed, read as a fresh start and claimed the
    playing straight back. Both sides now count themselves as still playing
    then, so only a real new start claims. SessionTest has a player whose pause
    lands 600 ms late (it fails with the old line).
  - A LAN link drops now and then (follow.log: lan-down/up around 21:44–21:47),
    and a handover sent then went nowhere. A device not on the LAN at the
    moment is now sent to through the Worker's room, which every device joins.
- **Handing a song to the phone waited on YouTube.** On the same network the PC
  now sends its own copy with it: the kept file (heard_store), or the link it
  plays from through the stream relay (only when the relay is on), served by
  Connect's cast server. The phone starts at once and asks YouTube nothing for
  that song.
- **Phone, fewer asks while YouTube refuses.** The player's lookup and the
  look-ahead for the same song are one request now (CachedStreamer, a lock
  per track). Three failed songs in a row within a minute stop and pause, with
  "YouTube isn't answering right now", rather than skipping through the queue
  and asking for every song (which kept the limit on). Failures log under
  `MildStream`, with the step and YouTube's answer.
- Phone UI: the "Playing here" pill is gone. The foot's devices button is lit
  (and named) while another device plays. Devices has no Cancel/Close.

## 2026-11-28: hand-offs that vanished, songs swapped for files

- A beacon refreshed a linked peer's `heard`, so a TCP link that died on one side
  stayed "up" on the other as long as beacons came. Only the lower id redials, so
  both sides waited forever, and a hand-off sent down the dead link was lost while
  the sender marked the other device as playing. Now only frames count as heard
  (Python `Lan._beacons`, Kotlin `Lan.heardBeacon`): a dead link drops after
  PEER_GONE and redials (loopback test: back in about 13 s).
- `hand` now carries an id `n`. The receiver answers `got` at once. The sender
  waits HAND_SURE (15 s) for that, or for any state from the receiver (older
  builds send no `got`), and otherwise plays on itself with "Could not reach X".
- The playing device re-sends its state every KEEP_ALIVE on every route (it was
  LAN-only), and the others drop an active device that is silent for STALE (70 s).
- Received rows play as the sender plays them. Rows carry `src` (`s` stream,
  `f` file). For a stream, or for any row with a link, no file of this device is
  looked up: a handed-back stream matched by ISRC to a library WAV that had since
  been converted to FLAC failed with "Could not open file". A song handed on from
  a LAN link forwards the first device's link, not a second hop. If that link
  dies, the song streams (`then` in the track, `local-lan-lost` in follow.log).
- `here_isrc` and `here_track`'s index matches skip files that no longer exist.

## 2026-12-08: the phone stopped hearing the laptop

- **Cause: the phone held another key.** Since 2026-12-06 no `connect-lan-up`.
  A listen on UDP 45261 heard the phone (192.168.1.31, a private MAC) beaconing
  every ~1.5 s with a tag that is not this key's, so every beacon was dropped
  silently and the two sat in different Worker rooms too. The phone had been
  paired again elsewhere (or its data cleared). Fix: pair it again from this
  laptop's code. `Lan._beacons` now logs `connect-other-key` (addr), once per
  address, so this shows in follow.log.
- **Found on the way: the laptop's beacons never left on Wi-Fi.** Windows sends
  255.255.255.255 by the lowest-metric interface only, here VirtualBox's
  host-only adapter (metric 25 vs Wi-Fi 45): the sniffer heard this laptop's own
  beacons only from 192.168.56.1. Links had still formed only because the
  laptop heard the phone and dialled it. `beacon` now also sends to each IPv4
  interface's directed broadcast (`_broadcasts`, via QNetworkInterface; not
  169.254.x), as the phone already did.
