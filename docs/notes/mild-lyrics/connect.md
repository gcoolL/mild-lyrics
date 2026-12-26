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
  A listen on UDP 45261 heard the phone (a private MAC) beaconing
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

## 2026-12-18: a device left on an old key is brought along; another code is said

- **Seen:** the phone and this PC beaconed under two keys (sniffed tags `83e8c880…` and
  `b81f7ca6…`) and never saw each other, on the LAN or the Worker. One had joined another
  code while the other was off, and so missed the `key` message that moves a group.
- **Earlier keys** (`Store.old`, `OLD_KEYS` = 4, newest first, kept in connect.json as codes)
  are kept by `use_code` and `_move_to`. `new_key` and `forget` clear them: leaving the others
  behind is what those are for.
- **Handover** (`_other_beacon`, `_hand_key`): `Lan.other` carries every Mild Connect beacon
  under a tag that is not ours. A tag of one of our earlier keys is unsealed with it. If the
  sender is in `known`, a second `Lan` under that old key (`wide=False`: UDP on an ephemeral
  port, beacons only to that address, so it steals nothing from the main one) links with it,
  sends `key` with the current key, and closes 1.5 s later (`HAND_KEY_WAIT` 20 s without a
  link). The stale side only does what it does for any `key`, so older builds follow too. Once
  per device per `HAND_KEY_AGAIN` (10 min). A device forgotten here is not brought along.
- **Another code** (`other_codes`): a tag no key of ours makes, from an address not our own, is
  listed for `OTHER_FOR` (20 s) and the device picker says "A device on this network (addr) uses
  another code. Pair it again to see it here."
- The phone (core/connect `Session.otherBeacon`/`handKey`, `Keep.old`) does the same; the
  protocol is unchanged. Tested both ways against the Kotlin session (OldKeyInteropTest with a
  real `Connect` on loopback), and desktop to desktop.

### 2026-12-22: a handed file's sound quality goes with it

A file handed to another device over the LAN plays there from a link (`http://…/c/<token>`). That device saw no quality: it tried to open the link with mutagen. Now the sender reads the file's headers (`SQ.read`, at once, not on a thread) and puts `q` in the row. The receiver keeps it on the track, and a device passing the song on sends it again. `SQ.look` and `SQ.read` never treat a link as a file; they read only what the link itself says.

### 2026-12-22: following another device only when wanted

Every state from the playing device re-pinned the window to it, including the paused keep-alive every 25 s. A player picked here by hand was thrown off, even with that device paused. `_show_remote(started)` now pins only:
- for a song sent or handed there from here (`play_there`, `hand_to`), within `HAND_FOLLOW` (15 s);
- or for a device that plays while nothing plays here (`clock.status`).

A device the window was moved off by hand (`_left`) comes back only when it starts a song (its first playing state, or a new `k`) with nothing playing here. A pin dropped because the reading was lost (`pin_lost`) doesn't count as a move. Test: test_connect_follow.py. test_connect_offsets links two copies over fixed ports (45371/45372) and fails when Connect tests overlap.

### 2026-12-24: words behind after a click, autoplay's songs, the volume

- **A line clicked here while the phone plays put the words 0.25 s behind, and they stayed there.** `Clock._apply` took the phone's seek for a player's own resume and held 0.25 s (`_bias`). The phone's `pos` has its start-up in it already. Readings now carry `source: "connect"` (as the phone's do since 2026-11-28) and get no hold, like the own player's. Test: test_connect_seek.py. The phone also says a pause or a start at once instead of at the next tick, and sends the place its own screen has (`Station.live`), not the session's copy.
- **Rows carry `au: 1`** for a song autoplay added (both apps, optional: older builds ignore it). `_play_rows` marks them `_auto_there`, `play_stream` turns that into `_auto`. The first row (the song playing) never is: autoplay here follows it. Without it every handed song counted as chosen by hand, and autoplay never topped up or replaced any.
- **The Queue page showed this PC's own (or Spotify's) queue while another device played.** `plugin_queue` walked past `LocalOverlay._remote`. It now asks it first; `queue_there()` puts that queue in front of the own player's on the Queue page, the song page and the up-next card. A row clicked sends `jump` with the queue's key (`Connect.jump`).
- **The volume** reached the phone, but its Fader writes the player's volume four times a second. The phone now sets and reports its media volume (a cast speaker's own while one plays).
- Tests: test_connect_autoplay.py. It and test_connect_window block port 9222, the session bus and the speakers: with Spotify open the test window followed it, and the test's play/pause would have gone there. In `unshare -rn` (with `ip link set lo up`) the Connect tests can run side by side.

### 2026-12-24: the volume slider went back for a moment; a phone with its screen off told nothing

- **The slider.** A device answers every `cmd` with a state at once. The phone's still carried the volume from before, and the next one came up to about a second later. `Clock.wants_volume` skips volumes for 1 s after setting one, so on a slow moment the old one showed, and a wheel's next notch counted from it. `Connect._vol_there` now keeps the volume set from here for `VOL_HOLD` (3 s), per device. The phone puts the new volume in its answer too. Test: test_connect_volume.py (reports 1.6 s late; 4 of 5 checks fail with `VOL_HOLD = 0`).
- **The screen off.** The phone's lyrics screen told the session from its frame loop, which stops with the screen: a PC following it kept the old song, place (2 s past the last report) and volume. While a paired device is linked, `Follow`'s loop now tells it (four times a second, once a second while paused, not at all without a song). Test: AwayTest (app androidTest), a real `Session` as the PC.

### 2026-12-24: a copy of the settings was a second "this PC"

- The phone kept switching between the song here and BURN IT DOWN: another session's test runs used a copy of the whole settings folder, `connect.json` included, so two programs sent songs under one id and key. A receiver cannot tell them apart.
- `Store._own`: `connect.json` now says which computer (`pc`) and which file (`at`) its id belongs to, as short hashes (`whereabouts`). Another file on the same computer: a new id, and off until switched on there (the pairing is kept). Another computer: a new id and its own name, still on. A file without the marks keeps its id and gets them. Protocol unchanged.
- The phone does the same with Android's id for the app (`ownId`): Android's own backup carries the settings to a new phone. The in-app backups of both apps never held the pairing.
- Not covered: two programs on the very same settings folder (the app is single-instance; tests use `--no-persist`). Tests should still run under `unshare -rn`.
- Tests: test_connect_copy.py (`CONNECT_DIR=` for another connect.py), OwnIdTest.

## 2026-12-24: limits on what the network sends

- Any host on the network can open the TCP port. A caller has `HI_WAIT` to send a hello sealed with the
  key, and at most `STRANGERS` wait at once; before, an open socket was held until the app closed.
- Beacons under another key are counted, not listed: neither the menu nor follow.log names an address.
- Numbers from a peer go through `listen_along.number()` when they arrive. JSON can carry NaN and 1e999,
  and `int()` of either raises inside a Qt slot.
- Lyrics are unpacked up to `TEXT_MAX`; a few kilobytes of zlib can hold gigabytes.
- The Worker's link gives up for good when its first try fails (started before the Wi-Fi was up, say).
  `Cloud` now makes a new one after `AGAIN_MS`.
- `_lyrics_key` was made of `id(body)`: the next song's lyrics can be made where the last ones were
  freed, and then were never sent. The body is held and counted instead; the count starts at a random
  number, so two runs of the app do not share keys.

## 2026-12-25: a skip on the phone skipped Spotify here

- `_command` went through `plugin_control`, which steers whatever the window follows. With the own player
  paused and Spotify started, the window follows Spotify, while the phone still shows the own player's song:
  its skip, previous, play and seek went to Spotify. `_command_unseen` gives them to the own player instead,
  or drops them when it has no song.
- The phone's own buttons now only reach the player its screen shows (`NowPlaying.shown`), and its own player
  counts as playing while it loads: a second skip in that moment went to a playing Spotify.

## 2026-12-26: the others changed song only once it sounded

- `_my_state` needs the window's id for the song. While a stream's link is looked for, `LocalPlayer.reading`
  gives none (one id now and another in a second loads the lyrics twice), so nothing was sent: the other
  devices stayed on the song before, its place running on, until the new one had its link (about 4 s for a
  song not looked up ahead). A song looked up ahead, or with a known Spotify id, was said at once.
- `_before_id` says it under its name instead: title, cover, place 0, paused, the queue moved on, and
  **`ld: 1`**, taken off once the id is there. No `lk` with it: the window can still be on the song before.
- A computer that hears `ld` gives its window no id either (`transport_reading`), so it does what the playing
  one's own window does: the name and cover at once, the lyrics once, under the final id.
- `ld` is optional. A build that does not know it (every phone build so far) shows the song under its name's
  id; when a Spotify id comes with the link it may load the lyrics a second time.
- The phone already says its song by name while it loads (`ConnectHost.observe`).
- Test: test_connect_loading.py (the old code: 7 ok, 5 failed). Confirmed on real devices the same day.

## 2026-12-26: the cover of a file only the phone has ("cov")

- A song file on the phone has no `art`: its cover is no address anybody else can load. Android 1.0.1 sends
  `cov` in the state instead, a link on the local network (`http://<phone>/s/<token>.jpg`), only when there is
  no https `art`. It can come a moment after the song; it is per album cover; the phone makes a new one when it
  changes network. The token is all it needs, and it works for as long as the app runs with Connect on.
- `covers.py` fetches it on a thread and keeps it among the local files' covers (`local-art`), so the window has
  a `file:` address as for a song file here: shown in the window and the media controls, never sent to
  Discord, listen along or another device, which take https only.
- Asked for only over the local network (`_via` is "lan"), from a private IPv4 address and a path of that exact
  form; no redirects, 6 s, 8 MB at most, and only bytes that are a picture. What gives nothing is left for 10 s.
- One link is asked for once (`_cov_files`), and a picture belongs to its link, so a slow one cannot land on the
  next song. A new link for the same song leaves the picture up until the new one is there.
- Test: test_connect_cover.py, the real window with a stand-in phone.
