# Writing a Mild Lyrics plugin

A plugin is a folder of Python that Mild Lyrics runs alongside the lyrics
window. It can follow what is playing, read the lyrics, drive the player, and
show its own settings in the drawer. Anyone can write one, try it locally, and
submit it to the marketplace, where everyone can install it from the **Plugins** tab of
the settings drawer.

Each plugin runs in a process of its own, walled in: it reads its own
folder, writes its own data folder, and reaches only what its plugin.json
asks for and the person installing it allows. On Linux the system itself
enforces that; elsewhere Python-level checks do, and people are told so
before the plugin runs. The marketplace also lists only plugins that have
been read and approved.

- [The folder](#the-folder)
- [plugin.json](#pluginjson)
- [Permissions](#permissions)
- [The walls](#the-walls)
- [The code](#the-code)
- [The api](#the-api)
- [Good habits](#good-habits)
- [Trying it](#trying-it)
- [Submitting it](#submitting-it)
- [Updating it](#updating-it)

A complete, small example is in [`example/now-playing-file`](example/now-playing-file):
it writes the song and the line being sung to text files for a stream overlay.

## The folder

    my-plugin/
      plugin.json      what it is, and its settings
      __init__.py      start(api) and stop()
      helper.py        anything else it imports, as `from . import helper`
      lib/             optional: third-party packages it bundles

Installed plugins live in Mild Lyrics' config folder, under `plugins/<id>/`;
**Settings → Plugins → Plugins folder** opens it. A plugin's own settings are
kept apart from its code, in `plugin-data/<id>/settings.json`, so updating a
plugin keeps them.

## plugin.json

```json
{
  "id": "now-playing-file",
  "name": "Now playing file",
  "version": "1.0.0",
  "api": 1,
  "author": "Your name",
  "homepage": "https://github.com/you/now-playing-file",
  "description": "One line, shown in the marketplace and beside the switch.",
  "settings": [
    {"heading": "Files"},
    {"key": "folder", "label": "Folder", "kind": "text", "default": "",
     "hint": "shown in the text box while it is edited"},
    {"key": "format", "label": "Song as", "kind": "choice",
     "choices": ["artist - title", "title"], "default": "artist - title"},
    {"key": "delay", "label": "Delay", "kind": "num",
     "min": -5000, "max": 5000, "step": 10, "format": "{:+.0f} ms", "default": 0},
    {"key": "token", "label": "Token", "kind": "secret", "default": ""},
    {"key": "enabled_extra", "label": "Extra", "kind": "bool", "default": false},
    {"key": "open", "label": "Folder", "kind": "action", "verb": "Open"}
  ]
}
```

| Field | |
|---|---|
| `id` | Lower-case letters, digits, `-` and `_`; at most 48. It is the folder's name once installed, and it cannot change later. |
| `name` | What the drawer and the marketplace call it. |
| `version` | Digits, letters, `.`, `+`, `-`. Compared as dotted numbers, so `1.10.0` is newer than `1.9.2`. |
| `api` | The plugin API it is written against: `1`, `2` for `control`, `spotify` and `lyrics`, `3` for `listener`, `4` for `renderer`, `5` for `overlay`, `6` for `player`, `7` for `audio_source`, `8` for `audio_effect`. A Mild Lyrics too old for it says so instead of loading it. |
| `author`, `homepage` | Optional; shown in the marketplace. `homepage` must be `https://`. |
| `description` | One line. |
| `renderers` | Optional (API 4): up to three names of renderers it draws, added to the Renderer setting when Mild Lyrics starts. A name a built-in renderer already has is left out. |
| `note` | Optional. A few lines shown under the plugin's tab title, above its rows: what its fields take, say. |
| `settings` | Rows in the plugin's own drawer tab, in this order. Optional. |
| `permissions` | What it needs beyond its own folder; see [Permissions](#permissions). Optional. |

Settings are declared here, not created from code, so the drawer can show a
plugin and its switch without running any of it. Each row is a heading
(`{"heading": "…"}`) or a setting with a `key`, a `label` and a `kind`:

| Kind | Holds | Needs |
|---|---|---|
| `bool` | `true` / `false` | |
| `choice` | one of `choices` | `choices` |
| `num` | a number, clamped to its range | `min`, `max`, `step`; optional `format` |
| `text` | a string | optional `hint` |
| `secret` | a string, kept in the settings file only | optional `hint` |
| `action` | nothing: a button | optional `verb` (the button's word) |

`default` is optional for every kind. A plugin is installed switched off.

## Permissions

Anything beyond its own folder and settings is asked for in `plugin.json`,
shown before it is installed or switched on, and asked again if an update
asks for more.

```json
"permissions": {
  "network": ["api.example.com", "*.cdn.example.com"],
  "player": true,
  "spotify": true,
  "listen": true,
  "media": true,
  "audio": true,
  "home_servers": true,
  "folders": [
    {"path": "config:other-app", "access": "read", "setting": "folder"},
    {"path": "config:other-app/extensions/mine", "access": "write",
     "setting": "folder", "within": "extensions/mine"}
  ]
}
```

| Permission | Lets it |
|---|---|
| `network` | Make HTTPS requests to these sites, and no others. `*.example.com` is its subdomains. There is no "anywhere". |
| `player` | `api.control`: play, pause, skip, seek, volume, open. |
| `spotify` | `api.spotify`: run JavaScript in Spotify's app, which can do anything the person's account can. Ask only if you truly need it. |
| `listen` | Accept connections from other apps on this computer, on the socket `api.listener()` hands it (API 3). |
| `media` | `api.player`: offer another music player for the window to follow, and take its buttons (API 6). |
| `audio` | `api.audio_source`: hand over the audio for songs Mild Lyrics streams, from its `network` sites or its folders (API 7). |
| `audio_effect` | `api.audio_effect`: be a stage of the Stereo Enhancer, changing the sound of what Mild Lyrics' own player plays, once the person adds it on the Sound page (API 8). |
| `home_servers` | Reach servers on the person's home network, over http or https on any port, but only while they switch on **Home servers** in the plugin's tab (off at first, and changeable any time without a restart). Home means a private address (`192.168.x.x`, `10.x.x.x`, `172.16-31.x.x`, `fd00::/8`, or Tailscale's `100.64.0.0/10`); never this computer's own loopback (`127.0.0.1`, `localhost`), where Mild Lyrics and Spotify listen. A server on this same computer is reached by its network address instead. With it, `audio_source` may hand over `http://` links on the home network too (API 7). |
| `folders` | Read, or read and write, a folder outside its own: `config:<name>` (the system's config folder, `~/.config` on Linux, `%APPDATA%` on Windows) or `home:<name>`. With `setting`, a text setting the person may fill instead (then `within` is the part below it). Never the home or config folder itself, and never Mild Lyrics' own. The path is a relative one: no `..`, no `\`, no second `:`. |

## The walls

A plugin's process can:

- read its own folder and Python's libraries, and read and write its data
  folder (`api.data_folder`, which is also its working directory and temp
  folder);
- make HTTPS requests to its listed sites. `requests`, `urllib` and most
  libraries go through Mild Lyrics' proxy on their own (it is in
  `HTTPS_PROXY`); there is no direct network and no DNS. On Linux it has a
  network of its own with nothing in it, so no address outside is reachable
  at all except through that proxy;
- with `listen`, accept connections on `api.listener()`: a listening socket
  on 127.0.0.1 Mild Lyrics opens for it (making its own would leave it
  where nothing can reach it);
- start threads.

It cannot read or change any other file, run programs, signal or attach to
other processes, open UDP, raw or Unix sockets, or load native code it
brings with it. Something it is refused raises `PermissionError`.

## The code

`__init__.py` needs a `start(api)`. A `stop()` is optional.

```python
_api = None
_last = ""

def start(api):
    global _api, _last
    _api, _last = api, ""
    api.every(0.25, tick)
    api.status(lambda: _last)

def tick(now):
    global _last
    if now["playing"] and now["title"] != _last:
        _last = now["title"]
        _api.log("now playing", now["title"], "at", round(now["pos"]), "s")

def stop():
    ...   # end your threads, close your sockets
```

`start` is called when the plugin is switched on (or the app starts with it
on). `stop` is called when it is switched off or the app quits. Switched on
again, `start` is called again on the same module, so reset module state
inside `start`.

If `start` raises, or one hook raises three times in a row, the plugin is
stopped and its switch says `failed · <the error>`. Everything is logged
to the terminal with the plugin's id; run Mild Lyrics from a terminal while
you work on one.

## The api

`start` is handed an `api` object. These are everything it has.

### Settings

| | |
|---|---|
| `api.get(key)` / `api[key]` | A setting's value. |
| `api.set(key, value)` | Change one: saved, and the drawer shows it. Not one a `folders` permission names as its `setting`: that is the person's to choose. |
| `api.reset()` | Every setting back to its default, but for those a `folders` permission names. |
| `api.on_change(fn)` | `fn(key, value)` after any of its settings changes. |
| `api.on_action(key, fn)` | `fn()` when the action row `key` is pressed. |

### What is playing

`api.every(seconds, fn)` calls `fn(now)` every `seconds` (0.1 at the
finest); `api.playback()` returns the same dict whenever asked.

| Key | |
|---|---|
| `tid` | The player's id for the track; `''` when nothing is playing. |
| `title`, `artist`, `album` | As the player gave them. |
| `shown_title`, `shown_artist` | As the window shows them: a guest credit moved from the title to the artists. |
| `art` | The cover's URL. |
| `spotify` | The Spotify track id, or `''`. |
| `spotify_match` | The Spotify track another player's song was matched to, if it has been. |
| `player` | Which player is followed: `'spotify'`, `'mpris:…'`, … |
| `any_player` | Whether **Any media player** is on (API 6). |
| `status`, `playing` | `'Playing'`, `'Paused'`, `'Stopped'` or `'Error'`; and a bool. |
| `pos`, `length` | Seconds into the song as the lyrics are drawn, and its length (0.0 when unknown). |
| `volume` | 0.0–1.0, or `None`. |
| `line`, `next` | The line being sung (`''` between lines), and the one after. |
| `bpm`, `beats` | The song's tempo as the window knows it (0.0 when it doesn't), and whether it has the song's beats (API 5). |

### Lyrics (API 2)

`api.lyrics()` returns the playing song's lyrics, or `None` when nothing is
playing:

| Key | |
|---|---|
| `tid` | The track they are for. |
| `state` | `'ready'`, `'pending'` (still being looked for), `'none'`, or `'kept'` (see below). |
| `doc` | The lyrics in Spicy Lyrics' shape (`{"Type": …, "Content": …}`), times in seconds; `None` unless ready. Don't change it. |
| `source` | Where they came from, as the window credits it. |
| `makers`, `uploaders` | Who made the sync: `[{"name", "url"}]`. |
| `offset` | Seconds the window draws them later by. |

Call it from a hook (`every`, `on_change`, …), not from your own thread.

Lyrics that came through the Spicy Lyrics API are not handed to plugins:
Spicy Lyrics' terms let them be shown in Mild Lyrics and nowhere else. For
those, `state` is `'kept'`, `doc` is `None` and `spicy` is `True`; `source`,
`makers` and `uploaders` are still there. `line` and `next` in the playback
state still say what is being sung.

### Driving the player (API 2)

Both need their [permission](#permissions); without it they raise
`PermissionError`.

`api.control(name, value=None)`: `PlayPause`, `Next`, `Previous`,
`seek` (seconds), `volume` (0.0–1.0), `open` (a `spotify:` URI, or a
`(context URI, track URI)` pair; Spotify's own app only). It takes effect at
the next plugin tick, the same way the window's own keys do.

`api.spotify(js)` evaluates JavaScript in Spotify's desktop app over the
connection Mild Lyrics reads it through, and returns the result. It blocks,
so call it from a thread of your own. It raises `ConnectionError` when there
is no Spotify page to ask.

### A renderer of its own (API 4)

A plugin that declares `"renderers": ["old karaoke"]` in its plugin.json
gets that name in the Renderer setting (from the next start). While it is
picked, the window draws what the plugin last handed it with
`api.renderer(name, scene)` for the playing track; `api.renderer(name,
None)` takes it away. Until there is a scene for this track (the plugin is
off, or still working it out) the karaoke renderer stands in. A song with
no clock is printed as a page, as the other renderers do.

The scene is the whole song at once, as pages that come up at their
`from` and go at their `to` (left out: when the next page comes up), and
a `flow` of lines the window pages itself. On a page the window wraps each
line to its width, shrinks the page if it would not fit, and centres it;
it wipes every fragment from `ink` to `sung` as it is sung, from where the
song is. Times are the
lyrics' own (as in `api.lyrics()`'s `doc`); the window adds the offset.
Build it again when `api.lyrics()` or what you show changes, not per frame.

```python
api.renderer("old karaoke", {
    "tid": lyrics["tid"],               # the track it is for; others are not drawn
    "background": "#000000",            # optional; the window's own otherwise
    "ink": "#ffffff", "sung": "#5888f8",
    "font": {"families": ["Verdana", "DejaVu Sans"], "weight": 400, "size": 0.82},
    "spacing": 2.05,                    # row to row, in row heights (1.3)
    "align": "centre",                  # or "left", "right"
    "fade": 0.25,                       # seconds a page fades in over
    "pages": [
        {"from": 9.0, "to": 18.4, "fade": 1.0, "spacing": 2.05, "lines": [
            {"frags": [{"text": "Hel", "start": 12.0, "end": 12.3, "joined": True},
                       {"text": "lo", "start": 12.3, "end": 12.8}]},
            {"text": "a whole line", "start": 13.0, "end": 15.0, "sung": "#f06ebe"},
            {"text": "Karaoke Version", "ink": "#5888f8", "size": 0.55, "weight": 700},
        ]},
    ],
})
```

Only the window knows how a line wraps at its size, so a plugin cannot
count rows itself. Lines in `flow` are paged after wrapping: each page
holds exactly `rows` wrapped rows, fewer only before a break, at the
`new_page` of a line, or where the next line would not fit (a line longer
than a page carries on over the next). They go in the order they are
sung, at one size for every flowed page.

```python
"flow": {
    "rows": 4,            # wrapped rows a page (1-12)
    "break": 6.0,         # a gap this long between lines starts a new page
    "lead": 3.0,          # a page after a break comes up this long before it
    "hold": 2.0,          # the last page stays this long after its last word
    "first_fade": 1.0,    # the first flowed page's fade-in (else the scene's)
    "lines": [...],       # as on a page, each with times; "new_page": True
},                        # starts a page with that line
```

At overlapping vocals, the next page takes over when its vocals start.
A page with `to` left out, such as a title card, stays until the first
flowed page comes up.

| Line key | |
|---|---|
| `frags` | `{"text", "start", "end", "joined"}`: `joined` glues it to the next with no space. A fragment without `start` is not wiped. |
| `text`, `start`, `end` | Instead of `frags`: one text, wiped across all its rows from `start` to `end` (or not at all without them). |
| `ink`, `sung`, `size`, `weight` | This line's own colours (`#rrggbb` or `#rrggbbaa`), size (times the scene's) and weight (100 ... 900). |

A line with no text is a blank row. At most 4000 pages and 4000 flowed lines, 24 lines on a
page, 400 fragments in a line and 60000 in the scene; a scene over a
limit is refused whole and logged. Clicking a line seeks to the window's
own line starting nearest it.

### Over the lyrics (API 5)

`api.overlay(image, **how)` shows a picture over the lyrics, in a corner of
the window; `api.overlay(None)` takes it away, as does switching the plugin
off. `image` is a GIF, WebP, PNG or JPEG of 16 MB or less in the plugin's
folder (a path relative to it) or its data folder. Call it again to change
anything; one picture per plugin.

Decoding runs outside the window in a disposable process (5 seconds and
512 MiB at most). Pictures must be on a local drive, with no symlinks or
Windows reparse points inside the plugin's folders, at most 1024 pixels on
either side, 256 frames and 8 MiB decoded RGBA pixels altogether. At most
eight distinct active pictures are admitted; the window retains at most
32 MiB of decoded frames and 16 MiB of scaled frames (12 and 6 with Memory
use on low, 4 and 2 on minimal). Pictures beyond these budgets are left
out and logged. Disabling the plugin releases its retained frames. To
reload changed image bytes at the same path, switch the plugin off and on.

The window animates it, from where the song is: it stops when the song
pauses, jumps when it seeks, and needs nothing more from the plugin.

| Key | |
|---|---|
| `size` | Its height in pixels (96); never taller than most of the window, or wider than half of it. |
| `corner`, `margin` | `'bottom-right'` (the default), `'bottom-left'`, `'top-right'` or `'top-left'`; pixels in from it (16). |
| `motion`, `speed` | `'stationary'` (default) or `'dvd'` to travel diagonally and bounce off the edges; movement speed in pixels per second (90, clamped to 5–600). The corner is the starting point. Movement follows song position too, pausing and seeking with it. |
| `frames` | The frame numbers to show, in order, if not all of them once each. |
| `beats` | Beats one loop takes. Without it the picture plays at its own speed. |
| `bpm` | With `beats`: keep to this tempo instead of the song's. |
| `fallback_bpm` | With `beats`: the tempo to keep while the window knows neither the song's beats nor its tempo. |
| `offset` | With `beats`: beats to start the loop later by. |
| `opacity`, `mirror`, `pixelated` | 0.0–1.0; flipped left to right; scaled without smoothing. |

### A player of its own (API 6)

For a music player Mild Lyrics cannot see by itself (one with a plugin
system but no system media controls, say), a plugin with the `media`
permission can tell the window what it plays. `api.player(reading)` hands
over the player's state; `api.player(None)` takes the player away, as does
switching the plugin off or five seconds without a reading.

| Key | |
|---|---|
| `title`, `artist`, `album`, `album_artist` | As the player has them. No title means nothing is playing. |
| `length`, `pos` | The song's length and where it is, in seconds. |
| `playing` | `True` while it plays. |
| `volume` | 0.0–1.0, or leave it out. |
| `art` | The cover: an `https://` address or a local image file's path. |
| `url` | The song's file, as a path or `file://` address, if it has one. |
| `app` | The player's name, as the player list and per-player offsets show it (the plugin's name if left out). |
| `identify` | `True` to have the song matched on Deezer by its tags or file name, as **Identify songs** does for the person's own files; needs `url` to be a file on this computer. |

The window runs the clock from when each reading arrives, so send one when
anything changes (a new song, play/pause, a seek) and every second or two
otherwise; there is no need to send more often. The player is
`plugin:<id>` among the others, followed when **Any media player** is on
(`playback()["any_player"]` says whether it is). Its new songs are followed
at once: they are not held back until a lyrics source knows them, as
browser tabs are.

`api.on_command(fn)` calls `fn(name, value)` when the window drives that
player: `PlayPause`, `Next`, `Previous`, `seek` (seconds) or `volume`
(0.0–1.0).

### Audio for streamed songs (API 7)

When Mild Lyrics plays a song it does not have the file for (from Home,
search or autoplay, say), it looks for a copy on YouTube. A plugin with
the `audio` permission can offer one first: from the person's own music
server, a service they pay for, or a folder of files.

```python
def find(track):
    hit = my_server_search(track["artist"], track["title"], track["length"])
    if hit is None:
        return None                 # YouTube is searched instead
    return {"url": hit.stream_url, "length": hit.seconds,
            "expires": time.time() + 6 * 3600}

api.audio_source(find)              # api.audio_source(None) stops offering
```

`fn(track)` is called on a thread of its own, up to two at a time (the song
asked to play and one coming up), so it may block on the network: it has 8
seconds for the song asked to play and 15 for one coming up. A raise is
logged and counts as `None`; it does not stop the plugin.

| `track` key | |
|---|---|
| `title`, `artist`, `album` | The song, as Apple Music names it where it knows it. |
| `length` | Seconds, or 0.0 when unknown. |
| `isrc`, `spotify` | Its ISRC and Spotify id, or `''`. |
| `now` | `True` for the song asked to play, `False` for one looked up ahead. |

| Answer key | |
|---|---|
| `url` | An `https://` link on a site `network` lists; with `home_servers` and its switch on, an `http://` or `https://` link on the home network; or a local file (a path or `file://` address) in the plugin's folders or a folder its `folders` permission grants. Anything else is refused and logged. |
| `length` | The file's length in seconds, if known. |
| `expires` | Unix time the link stops working (an hour from now if left out; at most a week). |

Plugins are asked in load order; the first answer plays. Returning `None`
means "I don't have it": that song is not asked about again until Mild
Lyrics restarts or the plugins that are switched on change. Not answering
in time is different: it is logged (`audio: no answer within 8s`),
YouTube is searched this once, and the plugin is asked again the next time
the song comes up. A YouTube result or a pasted link the person
picked plays as picked, without asking. A plugin's links are kept in
memory only, never written to the cache, so a token in one stays private.

### An audio effect (API 8)

With the `audio_effect` permission a plugin can be a stage of the Audio
Enhancer (the Sound page). Once the person switches it on under **Plugin
effects** there, every block of sound Mild Lyrics' own player plays passes
through it: after the equaliser, effects and room, before the limiter.

```python
from array import array

def louder_left(block, rate):
    # block: float samples, L, R, L, R... (an array('f')); return one as long
    out = array("f", block)
    for i in range(0, len(out), 2):
        out[i] *= 1.25
    return out

api.audio_effect(louder_left, latency=0.0)    # api.audio_effect(None) takes it away
```

`fn(block, rate)` is called on a thread of its own, one block at a time,
in order: a few hundred frames at the player's rate (`rate`, often 48000).
There is no numpy here (plugins load no native code), so keep it to what
plain Python does quickly. Each block must come back within half its own
length (about 5 ms); a late one is passed by unchanged and counted, and the
Sound page shows how many were. A raise, or an answer that is not an
`array('f')` as long as the block, is logged once and that block passes
by unchanged: the sound never stops for a plugin. `latency` is the
seconds of delay `fn` adds (0 to 1), taken off the lyrics' clock. Blocks
travel over a socket Mild Lyrics hands the plugin as it starts; there is
nothing to open. Cast, lyric videos and the system-wide mode leave plugin
stages out.

### Everything else

| | |
|---|---|
| `api.status(fn)` | `fn()` returns a few words shown beside the switch: `on · <words>`. |
| `api.toast(text)` | A short message in the window, as `<name>: text`. |
| `api.log(*bits)` | A line in the terminal's log, under the plugin's id. |
| `api.id`, `api.version` | The plugin's id, and the plugin API version of this Mild Lyrics. |
| `api.listener()` | With `listen` (API 3): a listening TCP socket on 127.0.0.1 for other apps to connect to. Check `hasattr(api, "listener")` to keep working on an older Mild Lyrics. |
| `api.folder` | The plugin's own installed folder (read-only in spirit: an update replaces it). |
| `api.data_folder` | A folder for its own files, kept across updates. |

## Good habits

Hooks run one at a time on the plugin's own main thread, so a slow one holds
up the plugin's next hooks (never the window).

- **Network and slow disk work go on a thread of your own**, never in a hook.
  The example's `_writer` thread is the pattern: hooks put jobs on a queue.
- `api.control`, `api.toast`, `api.set` and `api.spotify` are safe from any
  thread.
- End your threads in `stop()`. A daemon thread is fine for the app quitting,
  but switching the plugin off and on should not leave two running.
- Don't retry a failing service in a tight loop; back off, and say what is
  wrong through `api.status`.

### Bundling packages

Put pure-Python packages in `lib/` (`pip install --target lib <package>`);
native code a plugin brings is refused by the walls. Mild Lyrics adds `lib/`
to the end of Python's import path, so a package the app already has is used
instead of the bundled one, and the log says so. A module in `lib/` with the
same name as one of Mild Lyrics' own stops the plugin from starting.

## Trying it

**Settings → Plugins → Install a plugin** and pick your folder's
`plugin.json` (or a `.zip` of the folder); its permissions are shown first.
Restart Mild Lyrics, find the plugin's tab, and switch it on. To try a
change, install again: if its settings did not change, it restarts at once
on the new files; otherwise restart Mild Lyrics.

## Submitting it

**Settings → Plugins → Submit a plugin**, and pick its `plugin.json`. Mild
Lyrics checks it the same way it checks an install, zips the folder (without
`__pycache__`, `.git` or `tests`), shows what will be sent, and sends it for
review. Before you send it:

- **Nothing of yours may be in the folder**: keys, tokens, your settings,
  your paths. Settings belong in `settings` with an empty default; files the
  plugin makes belong in `api.data_folder`. Files whose names look private
  are pointed out before anything is sent.
- `description` says plainly what it does, and what it sends where.
- Bump `version` for every submission of an already-listed plugin.

Without the app, the same submission is one request:

    cd my-plugin/.. && zip -r my-plugin.zip my-plugin -x '*/__pycache__/*'
    curl --data-binary @my-plugin.zip -H 'Content-Type: application/zip' \
         -H 'X-Plugin: my-plugin 1.0.0' \
         https://raspy-snowflake-c23c.gcoolltm.workers.dev/plugins/submit

At most 5 MB, three submissions an hour. The answer names the submission.

### What review looks at

Every submission is read before it is listed: the code, every address it
talks to, what it reads and writes, and what changed since the version
already listed. It is turned down if it:

- sends anything anywhere its description does not say;
- reads files, keys or sessions it does not need for what it says it does;
- ships native code (`.so`, `.pyd`, `.dll`, `.exe`) that cannot be read, or
  code it downloads and runs later;
- is an update to somebody else's plugin;
- is unreadable on purpose (obfuscated, minified, packed).

A submission nobody has acted on is forgotten after 30 days. Nothing about
the submitter is kept: the Worker counts uploads by a keyed hash of the
address, deleted at 00:00 UTC.

## In the marketplace

Browse shows each plugin's downloads, size, author and the date its version
was published, and can be searched, sorted by downloads, recency or name,
and narrowed to what is installed or has an update. A download counts once a
day per address, so updating or reinstalling does not inflate it.

## Updating it

Change `version` in `plugin.json` and submit again. Once approved, anyone who
has it installed sees `<version> in Browse plugins` beside its switch the
next time they open Browse, and updates from there. A published version is
never replaced, so every change needs a new version.
