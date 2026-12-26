#!/usr/bin/env python3
"""Check this machine can run Mild Lyrics, and offer to install what it cannot.

Run it with no arguments:

    python3 mild-setup.py            (Linux, macOS)
    py -3 mild-setup.py              (Windows)

or use the wrapper for the platform, which finds a Python first and says
where to get one when there is none:

    ./setup.sh                       (Linux, macOS)
    setup.cmd                        (Windows -- double-click works too)

What is on the list is what the player and the editor import -- the two
programs in mild-lyrics/ and editor/ -- and the handful of outside programs they
shell out to. Nothing else in the tree is checked here.

Three questions, in this order, and nothing is installed without being asked:

  1. Is the Python here new enough, and does it have pip.
  2. Which packages are missing, per feature, so a missing one can be read
     as "no waveform" rather than as a name.
  3. Do the ones that ARE here actually work -- which is a different
     question, and the reason this exists next to a list of pip names.

That third question is the point of the whole file. An import is not a
working install: torch on a CPU older than its wheels kills the interpreter
outright with an illegal instruction, a PyQt6 with no platform plugin
imports and then cannot open a window, and soundfile without libsndfile
imports and fails on the first file. So every check here runs in a CHILD
interpreter, one line of output per package, flushed. A child that dies
takes nothing with it, and the package it died on is the one after the last
line it managed to print.

One group is still heavy, and without --heavy it is not mentioned at all.
Separating a vocal wants torch and demucs -- gigabytes, model weights on top,
and the only thing here whose failures are the machine's rather than the
package's. So it is asked for by name, with --heavy, and the question wants
the word "yes" typed out. What went with the forced aligner is the rest of that stack, the
CTC model and the voice detector, and the verdict this file used to reach
about whether to offer any of it: the one line about this machine is printed
now and decides nothing.

It also sets Spotify's debug port, through spicetify, keeping whatever other
launch flags are already there. That is the one setting neither program can
work around and nobody would guess; see spicetify_port.

`--uninstall` walks the same list backwards: each feature's packages (and
what they pulled in that nothing else needs), yt-dlp, the demucs weights,
the shortcuts, the debug port and the venv, each asked with Enter keeping it.

This is the front door. `mild-lyrics/doctor.py` is the room-by-room check --
players, the Spotify debug port, caches, credentials, and the desktop
shortcuts -- and is worth running after this one; the last line here offers.
"""

from __future__ import annotations

import argparse
import csv
import dataclasses
import json
import os
import pathlib
import platform
import re
import shutil
import subprocess
import sys
import sysconfig
import textwrap

ROOT = pathlib.Path(__file__).resolve().parent

WIN = os.name == "nt"
MAC = sys.platform == "darwin"
LINUX = not WIN and not MAC
# onnxruntime's DirectML build is for 64-bit Intel/AMD Windows only; Windows on Arm takes the plain one.
DML = WIN and platform.machine().lower() in ("amd64", "x86_64")
HERE = "win" if WIN else "mac" if MAC else "linux"

MIN_PY = (3, 10)
GB = 1024 ** 3

OK, WARN, BAD = "  OK  ", " ---- ", " !!!! "
SKIP = "  --  "
_fails: list[str] = []
_warns: list[str] = []


def wrap(text: str, first: str = "    ", rest: str = "    ") -> None:
    """A paragraph wrapped at a width a terminal will not fold for us."""
    print(textwrap.fill(" ".join(text.split()), width=76,
                        initial_indent=first, subsequent_indent=rest))


def spawn(cmd: list[str]) -> int:
    """Run a child that prints for itself, flushing our own buffer first so the
    lines stay in order."""
    sys.stdout.flush()
    sys.stderr.flush()
    return subprocess.run(cmd).returncode


def say(state: str, what: str, detail: str = "", fix: str = "") -> None:
    """One line for one question, and the thing to do when the answer is no.

    Deliberately the same shape as doctor.py's: a machine that has both of
    these run on it should not have to be read two ways.
    """
    print(f"[{state}] {what}" + (f"  {detail}" if detail else ""))
    if fix:
        for line in fix.strip().splitlines():
            print(f"         {line}")

    if state is BAD:
        _fails.append(what)
    elif state is WARN:
        _warns.append(what)


# -- what this project needs ------------------------------------------------


@dataclasses.dataclass(frozen=True)
class Dep:
    """One importable package and how to tell it really works: `module` vs
    `pip` names, a `smoke` expression, and an `instead` module that also
    counts."""
    module: str
    pip: str
    what: str
    smoke: str = ""
    instead: str = ""


@dataclasses.dataclass(frozen=True)
class Group:
    """A feature and the packages it needs; `need` is required, wanted,
    optional, heavy, or opt-in (never offered: installed with --add)."""
    key: str
    title: str
    why: str
    need: str
    deps: tuple[Dep, ...]
    only: str = ""
    warn: str = ""
    # Which program wants it: "lyrics" (Mild Lyrics), "editor" (the TTML
    # Editor), or "both". See --for.
    app: str = "both"
    use: str = ""                   # one line for the installers' checklists


GROUPS: tuple[Group, ...] = (
    Group(
        "core", "The window and the editor",
        "Both programs are Qt. Without this there is nothing to start.",
        "required",
        (Dep("PyQt6.QtWidgets", "PyQt6", "the whole user interface",
             "'Qt ' + __import__('PyQt6.QtCore', fromlist=['x'])"
             ".QT_VERSION_STR"),),
        use="The windows themselves; both programs need it.",
    ),
    Group(
        "audio", "Waveform",
        "The editor draws a song's loudness under the lines, so there is "
        "something to place syllables against. It reads the audio in-process.",
        "wanted",
        (Dep("numpy", "numpy", "the arithmetic under it",
             "'arithmetic ok' if m.zeros(4).sum() == 0 else 'wrong answers'"),
         Dep("soundfile", "soundfile", "reads wav and flac",
             "'libsndfile ' + m.__libsndfile_version__")),
        app="editor",
        use="The song's waveform under the lines, to time against.",
    ),
    Group(
        "yaml", "LRCLIB word syncs",
        "LRCLIB hands out word-by-word timing as a Lyricsfile, which is YAML. "
        "Without a YAML reader LRCLIB still gives its line-by-line syncs.",
        "wanted",
        (Dep("yaml", "PyYAML", "reads LRCLIB's Lyricsfile",
             "'PyYAML ' + m.__version__"),),
        app="lyrics",
        use="LRCLIB's word-by-word syncs, not just its lines.",
    ),
    Group(
        "words", "Syllables and romanisation",
        "Splitting a word where it is pronounced, and writing a line that is "
        "not in the Latin alphabet in one that is.",
        "optional",
        (Dep("pyphen", "pyphen", "hyphenation, in the editor's syllable split",
             "'%d languages' % len(m.LANGUAGES)"),
         Dep("pykakasi", "pykakasi", "Japanese kana to romaji"),
         Dep("pypinyin", "pypinyin", "Chinese to pinyin"),
         Dep("jieba", "jieba", "Chinese in words, for the editor's split "
             "by word"),
         Dep("uroman", "uroman", "everything else to the Latin alphabet")),
        use=("Splitting words into syllables, and romanisation of Japanese, "
             "Chinese and other scripts."),
    ),
    Group(
        "japanese", "Japanese read in context",
        "Reads Japanese a word at a time, so 解ってる is wakatteru and "
        "お人好し ohitoyoshi where pykakasi guesses a kanji at a time. "
        "Romaji, furigana and the editor's split all use it when it is "
        "here, and pykakasi when it is not. About 200 MB, most of it the "
        "dictionary.",
        "optional",
        (Dep("sudachipy", "sudachipy", "the word reader",
             "'Sudachi ' + m.__version__"),
         Dep("sudachidict_core", "sudachidict_core", "its dictionary",
             "'dictionary loads' if __import__('sudachipy').Dictionary("
             "dict='core') else ''")),
        use="Better Japanese readings, a word at a time (about 200 MB).",
    ),
    Group(
        "multiplayer", "Multiplayer",
        "Timing one lyric together, editor to editor with no server between "
        "them. QUIC carries it: encrypted, and pinned to a certificate made "
        "for each session. On Arch it is also `pacman -S python-aioquic`.",
        "optional",
        (Dep("aioquic", "aioquic", "the encrypted connection between editors",
             "'QUIC loads' if __import__('aioquic.quic.connection', "
             "fromlist=['x']) else ''"),),
        app="editor",
        use="Timing one lyric together, with voice chat.",
    ),
    Group(
        "mpris", "Reading the player",
        "Which song is playing and where it is up to, over the session bus. "
        "Without it the window can only follow Spotify, over the debug port.",
        "optional", (Dep("dbus", "dbus-python", "the session bus"),),
        only="linux",
        use="Following whatever player is playing, not only Spotify.",
    ),
    Group(
        "winmedia", "Reading the player",
        "The Windows media transport: which song is playing, in any player "
        "including the browsers, and the name of the output device. There "
        "are two packages with one API: winrt is the maintained one and has "
        "wheels through 3.14, while winsdk's last is for 3.12 -- and where "
        "winsdk is already installed and answering, that is this row "
        "satisfied and nothing needs installing. winrt ships one package per "
        "namespace, so each namespace the app touches is named here; the "
        "[all] extra is not used, because it pulls in every namespace those "
        "reference in turn -- most of the Windows API, hundreds of downloads.",
        "optional",
        (Dep("winrt.windows.media.control",
             "winrt-Windows.Media.Control", "what is playing",
             instead="winsdk.windows.media.control"),
         Dep("winrt.windows.media", "winrt-Windows.Media",
             "the playback types the session reports",
             instead="winsdk.windows.media"),
         Dep("winrt.windows.foundation",
             "winrt-Windows.Foundation",
             "the async call every one of these is made through",
             instead="winsdk.windows.foundation"),
         Dep("winrt.windows.foundation.collections",
             "winrt-Windows.Foundation.Collections", "the session list",
             instead="winsdk.windows.foundation.collections"),
         Dep("winrt.windows.media.devices",
             "winrt-Windows.Media.Devices",
             "which output it is playing to",
             instead="winsdk.windows.media.devices"),
         Dep("winrt.windows.devices.enumeration",
             "winrt-Windows.Devices.Enumeration", "that output's name",
             instead="winsdk.windows.devices.enumeration"),
         Dep("winrt.windows.storage.streams",
             "winrt-Windows.Storage.Streams", "the cover art bytes",
             instead="winsdk.windows.storage.streams"),
         Dep("winrt.windows.media.playback",
             "winrt-Windows.Media.Playback",
             "Mild Lyrics' own player in Windows' media controls",
             instead="winsdk.windows.media.playback")),
        only="win",
        use=("Following whatever player is playing, browsers included, not "
             "only Spotify."),
    ),
    Group(
        "localfiles", "Your own music files",
        "The home page's On this computer plays songs from your own folders. "
        "Without this they are listed by file name, with no album, length or "
        "cover; they still play.",
        "optional",
        (Dep("mutagen", "mutagen", "reads the tags and covers in music files",
             "'mutagen ' + m.version_string"),),
        app="lyrics",
        use="Tags, lengths and covers for the songs in your music folders.",
    ),
    Group(
        "liveviz", "Visualiser for other players",
        "The visualiser draws from Spotify's analysis of a song. For anything "
        "else -- a browser, another player, Mild Lyrics' own -- it listens to "
        "the song as it plays and works the same readings out itself.",
        "optional",
        (Dep("numpy", "numpy", "the arithmetic under it",
             "'arithmetic ok' if m.zeros(4).sum() == 0 else 'wrong answers'"),),
        app="lyrics",
        use="The visualiser for players other than Spotify.",
    ),
    Group(
        "sing", "Sing",
        "Turning the vocal down in songs Mild Lyrics plays itself. A small "
        "model (30 MB, fetched the first time) finds each song's vocal as it "
        "plays; ffmpeg reads the audio.",
        "optional",
        (Dep("numpy", "numpy", "the arithmetic under it",
             "'arithmetic ok' if m.zeros(4).sum() == 0 else 'wrong answers'"),
         # On Windows the DirectML build: the same CPU path, plus any GPU (checked once, sing.py).
         # The plain build imports as the same module, so on Windows the check asks for the
         # DirectML provider: an earlier CPU-only install fails it and is swapped (see install).
         Dep("onnxruntime", "onnxruntime-directml" if DML else "onnxruntime",
             "runs the model that finds the vocal",
             "[m.__version__ + ' DirectML' for _ in "
             "[m.get_available_providers().index('DmlExecutionProvider')]][0]"
             if DML else "m.__version__"),),
        app="lyrics",
        use="Home, Playing, Sing.",
    ),
    Group(
        "enhancer", "Stereo Enhancer",
        "An equaliser, bass and clarity, loudness, stereo width and a room, on "
        "the songs Mild Lyrics plays itself (and Sing, cast and lyric videos). "
        "ffmpeg reads the audio; this does the filtering.",
        "optional",
        (Dep("numpy", "numpy", "the arithmetic under it",
             "'arithmetic ok' if m.zeros(4).sum() == 0 else 'wrong answers'"),
         Dep("scipy", "scipy", "the filters and the room",
             "'filters ok' if __import__('scipy.signal', fromlist=['x']).sosfilt else 'no filters'")),
        app="lyrics",
        use="The Sound page: equaliser and effects on Mild Lyrics' own player.",
    ),
    Group(
        "cast", "Casting to a Chromecast",
        "Playing Mild Lyrics' own songs on a Chromecast or a Google Cast "
        "speaker or TV. DLNA and Sonos devices need nothing extra.",
        "optional",
        (Dep("pychromecast", "PyChromecast", "finds and drives Google Cast devices"),),
        app="lyrics",
        use="Home, Playing, Play on.",
    ),
    Group(
        "remote-qr", "Phone remote's QR code",
        "Draws the code your phone scans to open the remote. Without it the "
        "remote still works: you copy its link to the phone yourself.",
        "optional",
        (Dep("segno", "segno", "draws QR codes",
             "'draws' if m.make('x').matrix else 'no code'"),),
        app="lyrics",
        use="Home, Playing, Phone remote.",
    ),
    Group(
        "native-rate-win", "Exclusive mode",
        "Plays Mild Lyrics' own songs to the device in exclusive mode, at each "
        "song's own sample rate and untouched. Other apps are silent while a "
        "song plays.",
        "optional",
        (Dep("sounddevice", "sounddevice", "opens the device in exclusive mode",
             "'WASAPI' if any('WASAPI' in a['name'] for a in m.query_hostapis()) else 'no WASAPI'"),
         Dep("numpy", "numpy", "the arithmetic under it",
             "'arithmetic ok' if m.zeros(4).sum() == 0 else 'wrong answers'")),
        only="win", app="lyrics",
        use="Settings, Player, Exclusive mode.",
    ),
    Group(
        "liveviz-win", "Visualiser for other players",
        "On Windows the other players' sound is recorded off the output "
        "(loopback), which takes this package.",
        "optional",
        (Dep("soundcard", "soundcard", "records what the output plays"),),
        only="win", app="lyrics",
        use="The visualiser for players other than Spotify.",
    ),
    Group(
        "vocals", "Separating the vocal",
        "Taking the band out of your ears: demucs splits a song so its "
        "words can be timed against the vocal alone rather than against the "
        "mixture, where the loudest attack in a bar is a snare. Nothing else "
        "here needs it, and timing by hand works without it.",
        "heavy",
        (Dep("torch", "torch", "the runtime demucs sits on",
             "('CUDA: ' + m.cuda.get_device_name(0)) if "
             "(m.zeros(8).sum().item() == 0 and m.cuda.is_available()) "
             "else 'imports and computes; no CUDA device, so the CPU'"),
         Dep("demucs", "demucs", "separating the vocal from the mix",
             "__import__('demucs.pretrained') and "
             "'weights (~300 MB) download on the first real run'")),
        app="editor",
        use=("The vocal alone to time against. Several GB, and slow without an"
             " NVIDIA card."),
    ),
)


def wanted(g: Group) -> bool:
    return not g.only or g.only == HERE


APPS = {"lyrics": ("Mild Lyrics", "mild-lyrics.pyw"),
        "editor": ("TTML Editor", "ttml-editor.pyw")}


def choose_apps(args, ask: "Asker") -> frozenset:
    """Which of the two programs to set up: --for, or asked, or both.

    They share the window's core but not the rest -- the waveform, yt-dlp
    and the vocal separation are the editor's alone -- so somebody who only
    wants the lyrics is not handed the editor's downloads.
    """
    pick = {"lyrics": {"lyrics"}, "editor": {"editor"},
            "both": {"lyrics", "editor"}}

    if args.for_:
        return frozenset(pick[args.for_])

    if ask.check or ask.yes or not ask.tty:
        return frozenset(pick["both"])

    print("Which do you want to set up?\n"
          "    1  Mild Lyrics\n"
          "    2  TTML Editor\n"
          "    3  both")
    while True:
        try:
            got = input("    [1/2/3, Enter for both] ").strip()
        except (EOFError, KeyboardInterrupt):
            print()

            got = ""

        if got in ("", "3"):
            return frozenset(pick["both"])

        if got in ("1", "2"):
            return frozenset(pick["lyrics" if got == "1" else "editor"])


# -- choosing, for the installers ------------------------------------------
# install.ps1 and install.sh show this list as checkboxes before anything is
# installed, then run setup with --pick. Notes: docs/notes/install.md.


APP_USE = {"lyrics": "Synced lyrics for whatever you play, and a music "
                     "player of its own.",
           "editor": "Time lyrics yourself, syllable by syllable."}
PICKS_FILE = ".install-picks.json"


def catalogue(last: pathlib.Path | None = None) -> dict:
    """Everything an install can include here: the two apps, then categories of
    items, each with what it is for. `last` is a PICKS_FILE to start from."""
    cats: list[dict] = []

    for g in GROUPS:
        if not wanted(g):
            continue

        items = [{"id": f"{g.key}:{d.pip}", "name": d.pip, "what": d.what,
                  "on": g.need not in ("heavy", "opt-in")} for d in g.deps]
        same = next((c for c in cats
                     if c["title"] == g.title and c["app"] == g.app), None)

        if same:                         # liveviz + liveviz-win: one category
            same["items"] += items
            continue

        title = "The windows (Qt)" if g.key == "core" else g.title

        cats.append({"id": f"cat:{g.key}", "title": title,
                     "use": g.use or g.why, "why": g.why, "app": g.app,
                     "locked": g.need == "required", "items": items})

    progs = [{"id": "yt-dlp", "name": "yt-dlp", "on": True,
              "what": PROGRAMS["yt-dlp"]["what"]}]
    mgr = package_manager()

    if not shutil.which("ffmpeg") and mgr and mgr[1][0] != "sudo":
        progs.append({"id": "ffmpeg", "name": f"ffmpeg (through {mgr[0]})",
                      "what": PROGRAMS["ffmpeg"]["what"] + ", music video "
                              "backgrounds", "on": True})

    cats.append({"id": "cat:programs", "title": "Programs it runs",
                 "use": "Fetching songs and videos, and reading more audio "
                        "formats.",
                 "why": "Programs both apps start rather than import.",
                 "app": "both", "locked": False, "items": progs})
    if shutil.which("spicetify"):
        cats.append({
            "id": "cat:spotify", "title": "Spotify, through Spicetify",
            "use": "Lets Mild Lyrics read Spotify's search, queue and "
                   "visualiser data.",
            "why": "Spotify only answers on its debug port when Spicetify "
                   "starts it with that flag.",
            "app": "lyrics", "locked": False, "items": [
                {"id": "spotify:port", "name": "Debug port", "on": True,
                 "what": f"adds {PORT_FLAG} to Spicetify's launch flags"},
                {"id": "spotify:shortcut", "name": "Spotify shortcut",
                 "on": True, "what": f'a "{SPOTIFY_LINK}" shortcut that '
                                     "starts Spotify through Spicetify"},
                {"id": "spotify:open", "name": "Open Spotify", "on": True,
                 "what": "Mild Lyrics starts Spotify when it starts"}]})

    menu = ("Start menu entries" if WIN else "Apps in ~/Applications" if MAC
            else "App menu entries")
    links = [{"id": "shortcut:menu", "name": menu, "on": True,
              "what": "one for each app you install"}]

    if WIN:
        links.append({"id": "shortcut:desktop", "name": "Desktop shortcut",
                      "on": True, "what": "for Mild Lyrics (or the TTML "
                                          "Editor, when that is all)"})

    cats.append({"id": "cat:shortcuts", "title": "Shortcuts",
                 "use": "Where to start the apps from.",
                 "why": "Made by the installer once setup has finished.",
                 "app": "both", "locked": False, "items": links})

    apps = [{"id": f"app:{k}", "name": APPS[k][0], "what": APP_USE[k],
             "on": True} for k in ("lyrics", "editor")]

    for row in apps + [i for c in cats for i in c["items"]]:
        row["default"] = row["on"]       # what ticking its app brings back

    if last:
        try:
            was = json.loads(last.read_text(encoding="utf-8"))
            offered, picked = set(was["offered"]), set(was["picked"])
        except Exception:                                # noqa: BLE001
            offered = picked = set()

        for row in apps + [i for c in cats for i in c["items"]]:
            if row["id"] in offered:     # new items keep their default
                row["on"] = row["id"] in picked

    for c in cats:
        if c["locked"]:
            for i in c["items"]:
                i["on"] = True

    return {"apps": apps, "cats": cats}


def resolve_picks(text: str, cat: dict) -> set[str]:
    """The ids picked, from a comma list. Where whole categories ("cat:...")
    were also picked (zenity's flat list), unpicked categories drop out, and
    a picked one with none of its items picked means all of them."""
    got = {p.strip() for p in text.split(",") if p.strip()}
    flat = any(p.startswith("cat:") for p in got)

    for c in cat["cats"]:
        ids = {i["id"] for i in c["items"]}

        if c["locked"]:
            got |= ids
        elif flat and c["id"] not in got:
            got -= ids
        elif flat and not got & ids:
            got |= ids

    return got


def zenity_rows(cat: dict, apps: frozenset) -> list[str]:
    """The checklist as zenity --list reads it on stdin: one field a line,
    four a row (tick, id, name, what for)."""
    rows: list[str] = []

    for c in cat["cats"]:
        if c["app"] != "both" and c["app"] not in apps:
            continue

        tag = "" if c["app"] == "both" else f"  ({APPS[c['app']][0]})"
        on = c["locked"] or any(i["on"] for i in c["items"])

        rows += ["TRUE" if on else "FALSE", c["id"],
                 f"{c['title']}{tag}" + ("  (needed)" if c["locked"] else ""),
                 c["use"]]
        for i in c["items"]:
            rows += ["TRUE" if i["on"] else "FALSE", i["id"],
                     f"        {i['name']}", i["what"]]

    return [r.replace("\n", " ") for r in rows]


def app_tick(cat: dict, on: dict, app: str, now: bool) -> None:
    """An app ticked or unticked, in `on`: its own categories go back to their
    defaults or off; shared ones too while the other app is off."""
    on[f"app:{app}"] = now
    other = on["app:editor" if app == "lyrics" else "app:lyrics"]

    for c in cat["cats"]:
        if c["locked"] or c["app"] not in (app, "both"):
            continue

        if c["app"] == "both" and other:
            continue

        for i in c["items"]:
            on[i["id"]] = now and i["default"]


def choose(cat: dict, apps: frozenset | None = None) -> set[str] | None:
    """The checklist in a terminal: numbers switch a category or an item,
    letters an app. The picked ids, or None when stopped."""
    on = {r["id"]: r["on"] for r in cat["apps"]}

    for c in cat["cats"]:
        for i in c["items"]:
            on[i["id"]] = i["on"]

    if apps is not None:
        for k in ("lyrics", "editor"):
            if (k in apps) != on[f"app:{k}"]:
                app_tick(cat, on, k, k in apps)

    names = {"lyrics": APPS["lyrics"][0], "editor": APPS["editor"][0]}

    print("\nChoose what to install. Type what to switch on or off and press "
          "Enter:\na letter for an app (its categories follow it), a number "
          "for a whole category,\nor 2.1 for one item (several at once with "
          "spaces). Press Enter on its own\nto install, q to stop.")
    while True:
        print()
        for n, a in zip("ab", cat["apps"]):
            wrap(f"[{'x' if on[a['id']] else ' '}] {n}  {a['name']}  --  "
                 f"{a['what']}", "  ", " " * 9)

        for n, c in enumerate(cat["cats"], 1):
            ids = [i["id"] for i in c["items"]]
            k = sum(on[i] for i in ids)
            mark = "x" if k == len(ids) else "-" if k else " "
            tag = "" if c["app"] == "both" else f"  ({names[c['app']]})"

            print(f"\n  [{mark}] {n}  {c['title']}{tag}"
                  + ("  (needed)" if c["locked"] else ""))
            wrap(c["use"], "         ", "         ")
            for m, i in enumerate(c["items"], 1):
                wrap(f"[{'x' if on[i['id']] else ' '}] {n}.{m}  {i['name']}"
                     f"  --  {i['what']}", "         ", " " * 16)

        try:
            got = input("\n  > ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            print()
            return None

        if got in ("q", "quit"):
            return None

        if not got:
            if not on["app:lyrics"] and not on["app:editor"]:
                print("  Pick at least one of the apps (a or b).")
                continue

            return {a["id"] for a in cat["apps"] if on[a["id"]]} | {
                i["id"] for c in cat["cats"]
                if c["app"] == "both" or on[f"app:{c['app']}"]
                for i in c["items"] if on[i["id"]] or c["locked"]}

        for word in got.replace(",", " ").split():
            if word in ("a", "b"):
                key = ("lyrics", "editor")["ab".index(word)]

                app_tick(cat, on, key, not on[f"app:{key}"])
                continue

            n, _, m = word.partition(".")

            try:
                c = cat["cats"][int(n) - 1]
                rows = [c["items"][int(m) - 1]] if m else c["items"]
            except (ValueError, IndexError):
                print(f"  No {word} on the list.")
                continue

            if c["locked"]:
                print(f"  {c['title']} is needed, so it stays on.")
                continue

            flip = not all(on[r["id"]] for r in rows)

            for r in rows:
                on[r["id"]] = flip

            if flip and c["app"] != "both":
                on[f"app:{c['app']}"] = True     # wanted for an app: that app


def save_picks(picks: set[str]) -> None:
    """What was offered and picked, so the installer's next run starts there."""
    if (ROOT / ".git").exists():
        return

    cat = catalogue()
    apps = {a["id"][4:] for a in cat["apps"] if a["id"] in picks}
    # Only what was on the list: an app's rows keep their defaults until shown.
    offered = [r["id"] for r in cat["apps"]] + [
        i["id"] for c in cat["cats"] if c["app"] == "both" or c["app"] in apps
        for i in c["items"]]

    try:
        (ROOT / PICKS_FILE).write_text(json.dumps(
            {"offered": offered, "picked": sorted(picks)}), encoding="utf-8")
    except OSError:
        pass


# -- asking the child ------------------------------------------------------


_PROBE = r'''
import importlib, json, sys

def version(mod, dist):
    v = getattr(mod, "__version__", "")
    if not v:
        try:
            from importlib.metadata import version as _v
            v = _v(dist)
        except Exception:
            v = ""
    return str(v)

for spec in json.loads(sys.stdin.read()):
    row = {"module": spec["module"]}
    try:
        mod = importlib.import_module(spec["module"])
        row["ok"] = True
        row["version"] = version(mod, spec["pip"])
        if spec["smoke"]:
            try:
                row["note"] = str(eval(spec["smoke"], {"m": mod}) or "")
            except BaseException as exc:
                row["note"] = ""
                row["broke"] = "%s: %s" % (type(exc).__name__, exc)
    except BaseException as exc:
        row["ok"] = False
        row["why"] = "%s: %s" % (type(exc).__name__, exc)
    print(json.dumps(row), flush=True)
'''


def died(code: int) -> str:
    """How a child interpreter ended, in words (illegal instruction, access
    violation...)."""
    if code < 0:
        try:
            import signal

            name = signal.Signals(-code).name
        except Exception:
            name = f"signal {-code}"

        extra = {"SIGILL": " -- illegal instruction",
                 "SIGSEGV": " -- segmentation fault",
                 "SIGKILL": " -- killed, usually by the out-of-memory killer",
                 "SIGABRT": " -- aborted"}.get(name, "")

        return f"{name}{extra}"

    known = {0xC000001D: "illegal instruction",
             0xC0000005: "access violation",
             0xC0000409: "stack buffer overrun",
             0xC0000135: "a DLL it needs is not on this machine"}

    if code in known:
        return f"0x{code:08X} -- {known[code]}"

    return f"exit code {code}"


def probe(python: pathlib.Path, deps: tuple[Dep, ...]) -> dict[str, dict]:
    """Import each of `deps` in one child and report each; a crash is pinned on
    the package that never printed."""
    spec = []

    for d in deps:
        spec.append({"module": d.module, "pip": d.pip, "smoke": d.smoke})
        if d.instead:
            spec.append({"module": d.instead, "pip": d.pip, "smoke": ""})

    try:
        # The project's own pylibs folder counts: it is where the pure-Python
        # packages go on a Python the distribution manages, and the app reads
        # it too (see lyric_doc.PYLIBS).
        env = dict(os.environ)
        env["PYTHONPATH"] = os.pathsep.join(
            x for x in (env.get("PYTHONPATH", ""), str(PYLIBS)) if x)
        got = subprocess.run([str(python), "-c", _PROBE],
                             input=json.dumps(spec), text=True,
                             capture_output=True, timeout=300, env=env)
    except subprocess.TimeoutExpired:
        return {x["module"]: {"module": x["module"], "ok": False,
                              "why": "the import did not finish in 5 minutes"}
                for x in spec}

    rows: dict[str, dict] = {}

    for line in (got.stdout or "").splitlines():
        try:
            row = json.loads(line)
        except Exception:
            continue

        rows[row["module"]] = row

    if got.returncode != 0:
        left = [x["module"] for x in spec if x["module"] not in rows]

        if left:
            blame, rest = left[0], tuple(
                Dep(x["module"], x["pip"], "", x["smoke"])
                for x in spec if x["module"] in left[1:])
            rows[blame] = {"module": blame, "ok": False,
                           "crash": died(got.returncode),
                           "why": "the import ended the interpreter "
                                  f"({died(got.returncode)})"}

            # Everything after it was never asked -- the child was gone. Ask
            # again without the one that killed it, rather than report a pile
            # of packages as missing on the strength of never having been
            # looked for. Each round is one package shorter, so this ends.
            if rest:
                rows.update(probe(python, rest))

    for x in spec:
        rows.setdefault(x["module"], {"module": x["module"], "ok": False,
                                      "why": "not installed"})

    side = sing_python()
    lack = tuple(d for d in deps if d.pip in ORT_PIPS and not rows[d.module].get("ok"))

    if side is not None and lack and pathlib.Path(python) != side:
        got = probe(side, lack)             # Sing's own Python answers for onnxruntime

        for d in lack:
            if got.get(d.module, {}).get("ok"):
                rows[d.module] = {**got[d.module], "note": f"in Sing's own Python ({SING_PY.name})"}

    return rows


def old_winrt() -> str:
    """The abandoned `winrt` distribution's version, or "": it shadows the real
    projection (winrt-runtime plus winrt-Windows.*)."""
    if not WIN:
        return ""

    try:
        import importlib.metadata as md

        return md.version("winrt") or "installed"
    except Exception:                                    # noqa: BLE001
        return ""


def report(group: Group, rows: dict[str, dict]) -> list[Dep]:
    """Print a line per package and return those not working, smoke failures
    included."""
    state = {"required": BAD, "wanted": WARN,
             "optional": WARN, "heavy": WARN, "opt-in": OK}[group.need]
    broken: list[Dep] = []

    for dep in group.deps:
        row = rows.get(dep.module, {})
        other = rows.get(dep.instead, {}) if dep.instead else {}

        if not row.get("ok") and other.get("ok"):
            say(OK, f"{group.title}: {dep.pip}",
                f"{dep.instead.split('.')[0]} "
                f"{other.get('version', '')}".strip()
                + " answers for it")
            continue

        if not row.get("ok"):
            broken.append(dep)

            why = row.get("why", "not installed")
            crash = row.get("crash")

            say(state, f"{group.title}: {dep.pip}",
                "not installed" if why == "not installed" else why,
                "" if not crash else
                "It is installed -- importing it is what killed the child\n"
                "interpreter, so nothing that imports it can run here. That is\n"
                "the wheel against this machine, not a missing package:\n"
                "reinstalling the same one will do the same thing.")
            continue

        seen = " ".join(x for x in (row.get("version", ""),
                                    row.get("note", "")) if x)

        if row.get("broke"):
            broken.append(dep)
            say(state, f"{group.title}: {dep.pip}",
                f"{row.get('version', '')} imports, and then does not work",
                row["broke"] + "\n" + (
                    "This is the CPU-only onnxruntime; Sing on Windows wants the\n"
                    "DirectML build, which also runs on the GPU. Installing swaps it."
                    if "DmlExecutionProvider" in row["broke"] else
                    "The package is installed. Something it needs outside Python\n"
                    "-- a shared library, a program on PATH -- is what is missing."))
            continue

        say(OK, f"{group.title}: {dep.pip}", seen or dep.what)

    return broken


# -- what this machine is --------------------------------------------------


def ram_gb() -> float:
    """Total memory, or 0.0 where this platform will not say.

    For the line that says what this machine is, and nothing else now: the
    group whose failures were the machine's rather than the package's went
    with the aligner.
    """
    try:
        if WIN:
            import ctypes

            class Status(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong),
                            ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong),
                            ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong),
                            ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong),
                            ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]

            st = Status()
            st.dwLength = ctypes.sizeof(Status)

            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st))
            return st.ullTotalPhys / GB

        if MAC:
            got = subprocess.run(["sysctl", "-n", "hw.memsize"],
                                 capture_output=True, text=True, timeout=10)

            return int(got.stdout.strip()) / GB

        return (os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")) / GB
    except Exception:
        return 0.0


def machine() -> dict:
    """What this machine is, for the one line that says so."""
    return {"ram": ram_gb(), "cores": os.cpu_count() or 0,
            "free": shutil.disk_usage(ROOT).free / GB}


def managed(python: pathlib.Path) -> bool:
    """Whether this interpreter belongs to the operating system (PEP 668
    EXTERNALLY-MANAGED), where pip and --user are refused."""
    if str(python) == sys.executable:
        stdlib = sysconfig.get_path("stdlib")
    else:
        try:
            got = subprocess.run(
                [str(python), "-c",
                 "import sysconfig;print(sysconfig.get_path('stdlib'))"],
                capture_output=True, text=True, timeout=30)
            stdlib = got.stdout.strip()
        except Exception:
            return False

    return bool(stdlib) and (pathlib.Path(stdlib) / "EXTERNALLY-MANAGED").exists()


def in_venv(python: pathlib.Path) -> bool:
    if str(python) == sys.executable:
        return sys.prefix != sys.base_prefix

    try:
        got = subprocess.run(
            [str(python), "-c",
             "import sys;print(sys.prefix != sys.base_prefix)"],
            capture_output=True, text=True, timeout=30)

        return got.stdout.strip() == "True"
    except Exception:
        return False


def venv_python(venv: pathlib.Path) -> pathlib.Path:
    return venv / ("Scripts" if WIN else "bin") / ("python.exe" if WIN
                                                   else "python3")


def make_venv(venv: pathlib.Path) -> pathlib.Path | None:
    """Build a virtual environment at `venv` with --system-site-packages and
    return its interpreter."""
    print(f"\nMaking a virtual environment in {venv} ...")
    try:
        subprocess.run([sys.executable, "-m", "venv",
                        "--system-site-packages", str(venv)], check=True)
    except Exception as exc:                                # noqa: BLE001
        say(BAD, "Virtual environment", f"could not be made ({exc})",
            "python3-venv may not be installed. On Debian and Ubuntu that is\n"
            "a separate package:\n"
            "    sudo apt install python3-venv" if LINUX else
            "The output above says why. Nothing was installed into it.")
        return None

    got = venv_python(venv)

    if not got.exists():
        say(BAD, "Virtual environment", f"no interpreter at {got}")
        return None

    say(OK, "Virtual environment", str(got))
    return got


# -- asking the person -----------------------------------------------------


class Asker:
    """Every yes/no in one place: --check always answers no, and with no
    terminal the default stands."""

    def __init__(self, check: bool, yes: bool, heavy: bool) -> None:
        self.check, self.yes, self.heavy = check, yes, heavy
        self.tty = sys.stdin is not None and sys.stdin.isatty()

    def ask(self, question: str, default: bool = True,
            spell_it: bool = False) -> bool:
        if self.check:
            print(f"    {question} -- not asked, this is a check only")
            return False

        if spell_it and not self.heavy and not self.tty:
            print(f"    {question} -- no, and nobody here to ask "
                  "(pass --heavy to mean it)")
            return False

        if self.yes and not spell_it:
            print(f"    {question} {'yes' if default else 'no'} (--yes takes "
                  "the answer in caps)")
            return default

        if self.heavy and spell_it and self.yes:
            print(f"    {question} yes (--yes --heavy)")
            return True

        if not self.tty:
            # No terminal and no --yes: this is a pipe, a hook or a first-boot
            # image, and none of those asked for anything to be installed.
            print(f"    {question} -- nobody here to ask, so no. "
                  "--yes means it.")
            return False

        hint = "type the word yes" if spell_it else ("Y/n" if default else "y/N")

        try:
            got = input(f"    {question} [{hint}] ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            print()
            return False

        if spell_it:
            return got == "yes"

        return default if not got else got.startswith("y")


# -- installing ------------------------------------------------------------


def pip_ready(python: pathlib.Path, ask: Asker) -> bool:
    got = subprocess.run([str(python), "-m", "pip", "--version"],
                         capture_output=True, text=True)

    if got.returncode == 0:
        say(OK, "pip", got.stdout.strip().split(" (")[0])
        return True

    say(WARN, "pip", "this Python has none",
        "Nothing can be installed without it. It ships with Python and can\n"
        "be put back from the standard library:\n"
        f"    {python} -m ensurepip --upgrade")
    if not ask.ask("Run ensurepip now?", default=True):
        return False

    return spawn([str(python), "-m", "ensurepip", "--upgrade"]) == 0


def install(python: pathlib.Path, pips: list[str], extra: list[str]) -> bool:
    """Hand the list to pip and let it draw its own progress.

    Not captured on purpose. A torch download is minutes long and a silent
    minute is indistinguishable from a hang, so pip's own output is the
    status here; this only says which command it was and what came of it.
    """
    side = [p for p in pips if p in ORT_PIPS and has_build(python, p) is False]

    if side:
        rest = [p for p in pips if p not in side]
        made = make_sing_python(python, side)

        return (install(python, rest, extra) if rest else True) and made

    if WIN and "onnxruntime-directml" in pips:
        # onnxruntime and onnxruntime-directml fill the same folder: installed over the plain
        # (CPU-only) build, the two share files and removing either breaks the other. Both go
        # first, so the DirectML build lands alone.
        off = [str(python), "-m", "pip", "uninstall", "-y", "onnxruntime", "onnxruntime-directml"]

        print("\n    " + " ".join(off) + "\n")
        try:
            spawn(off)
        except KeyboardInterrupt:
            print("\n    stopped.")
            return False

    cmd = [str(python), "-m", "pip", "install", *extra, *pips]

    # Printed for reading and for copying, and run through a list rather than
    # a shell -- so the quotes are only for the copy. PowerShell reads a bare
    # winrt-Windows.Media.Control[all] as an array subscript and drops the
    # extra, which is the whole bug this line is here to fix.
    print("\n    " + " ".join(f'"{c}"' if "[" in c else c for c in cmd) + "\n")
    try:
        return spawn(cmd) == 0
    except KeyboardInterrupt:
        print("\n    stopped.")
        return False


# Sing's own Python: onnxruntime builds for a few Pythons only (none yet for 3.15, none past 3.13
# on Intel Macs). Where the app's Python has none, Sing's splitting child runs on .sing-python;
# the app itself needs only numpy. Notes: docs/notes/mild-lyrics/sound/sing.md.
SING_PY = ROOT / ".sing-python"
SING_RANGE = ">=3.11,<3.14"         # Pythons onnxruntime builds for on every platform it has
ORT_PIPS = ("onnxruntime", "onnxruntime-directml")


def sing_python() -> pathlib.Path | None:
    """Sing's own interpreter, when setup made one."""
    exe = SING_PY / ("Scripts/python.exe" if WIN else "bin/python")

    return exe if exe.is_file() else None


def has_build(python: pathlib.Path, pip_name: str) -> bool | None:
    """Whether the package index has a build of `pip_name` that `python` can install; None when it
    could not be asked (offline, a pip too old for `pip index`)."""
    try:
        got = subprocess.run([str(python), "-m", "pip", "index", "versions", pip_name],
                             capture_output=True, text=True, timeout=120)
    except Exception:                                    # noqa: BLE001
        return None

    if got.returncode == 0:
        return True

    return False if "No matching distribution" in got.stdout + got.stderr else None


def _uv(python: pathlib.Path, tmp: str) -> str | None:
    """uv (one program that can fetch a Python): on PATH, else from PyPI into `tmp`."""
    have = shutil.which("uv")

    if have:
        return have

    got = subprocess.run([str(python), "-m", "pip", "install", "--quiet", "--target", tmp, "uv"],
                         capture_output=True, text=True, timeout=900)

    if got.returncode != 0:
        print("    " + ((got.stderr or got.stdout).strip().splitlines() or ["pip failed"])[-1])
        return None

    for p in sorted(pathlib.Path(tmp).rglob("uv.exe" if WIN else "uv")):
        if p.is_file():
            return str(p)

    return None


def make_sing_python(python: pathlib.Path, pips: list[str]) -> bool:
    """.sing-python made afresh on a Python that onnxruntime builds for (one on this machine, else
    one uv fetches), with numpy and `pips` in it."""
    import tempfile

    print(f"\n    {', '.join(pips)} has no build for this Python ({platform.python_version()}, "
          f"{platform.system()} {platform.machine()}).\n"
          f"    Sing gets a Python of its own instead, in {SING_PY}.\n", flush=True)

    ok = False

    with tempfile.TemporaryDirectory() as tmp:
        uv = _uv(python, tmp)

        if uv is None:
            print("    could not get uv, which sets that Python up", flush=True)
        else:
            shutil.rmtree(SING_PY, ignore_errors=True)
            try:
                ok = (spawn([uv, "venv", "--python", SING_RANGE, str(SING_PY)]) == 0
                      and sing_python() is not None
                      and spawn([uv, "pip", "install", "--python", str(sing_python()),
                                 "numpy", *pips]) == 0)
            except KeyboardInterrupt:
                print("\n    stopped.")

    if not ok:
        shutil.rmtree(SING_PY, ignore_errors=True)

    return ok


def package_manager() -> tuple[str, list[str]] | None:
    """This platform's own installer as (name, command prefix); root-needing
    ones are only printed."""
    if MAC and shutil.which("brew"):
        return "brew", ["brew", "install"]

    if WIN and shutil.which("winget"):
        return "winget", ["winget", "install", "-e", "--id"]

    for name, cmd in (("pacman", ["sudo", "pacman", "-S", "--needed"]),
                      ("apt", ["sudo", "apt", "install"]),
                      ("dnf", ["sudo", "dnf", "install"]),
                      ("zypper", ["sudo", "zypper", "install"])):
        if shutil.which(name):
            return name, cmd

    return None


PROGRAMS = {
    "yt-dlp": {
        "app": "both",
        "what": "fetching a song's audio: the editor's waveform for a song it "
                "has no file for, and songs Mild Lyrics plays itself without Spotify",
        "pip": "yt-dlp",
        "names": {"brew": "yt-dlp", "winget": "yt-dlp.yt-dlp", "apt": "yt-dlp",
                  "dnf": "yt-dlp", "pacman": "yt-dlp", "zypper": "yt-dlp"},
    },
    "ffmpeg": {
        "what": "animated album covers, and audio soundfile cannot read "
                "itself -- mp3, m4a, opus",
        "names": {"brew": "ffmpeg", "winget": "Gyan.FFmpeg", "apt": "ffmpeg",
                  "dnf": "ffmpeg", "pacman": "ffmpeg", "zypper": "ffmpeg"},
    },
}


PORT_FLAG = "--remote-debugging-port=9222"


def spicetify_port(ask: "Asker") -> None:
    """Add the debug port to Spicetify's launch flags through its CLI, keeping
    the other flags. Never in --check mode."""
    exe = shutil.which("spicetify")

    if not exe:
        say(WARN, "Spotify debug port", "no spicetify on PATH",
            "The port is set in Spicetify's launch flags, and Spotify has to\n"
            "be started BY Spicetify for them to apply. Without it the window\n"
            "falls back to the session bus, which carries the song and the\n"
            "clock but not the search, the queue or the visualiser.")
        return

    try:
        got = subprocess.run([exe, "config", "spotify_launch_flags"],
                             capture_output=True, text=True, timeout=20)
        flags = (got.stdout or "").strip()
    except Exception as exc:                             # noqa: BLE001
        say(WARN, "Spotify debug port", f"could not read the flags ({exc})")
        return

    if "remote-debugging-port" in flags:
        say(OK, "Spotify debug port", flags)
        return

    if ask.check:
        say(WARN, "Spotify debug port", flags or "(no launch flags set)",
            f"Run this without --check and it is set to:\n"
            f"    {'|'.join([x for x in flags.split('|') if x] + [PORT_FLAG])}")
        return

    want = "|".join([x for x in flags.split("|") if x] + [PORT_FLAG])

    try:
        done = subprocess.run([exe, "config", "spotify_launch_flags", want],
                              capture_output=True, text=True, timeout=30)
    except Exception as exc:                             # noqa: BLE001
        say(WARN, "Spotify debug port", f"could not set it ({exc})")
        return

    if done.returncode != 0:
        say(WARN, "Spotify debug port", "spicetify would not take it",
            (done.stderr or done.stdout or "").strip()[:200])
        return

    say(OK, "Spotify debug port", want,
        "Set. It applies the next time Spicetify starts Spotify -- close\n"
        "Spotify and run `spicetify auto`, or start it from a shortcut that\n"
        "does.")


SPOTIFY_LINK = "Spotify (with debug port)"


def spotify_shortcut(ask: "Asker") -> None:
    """Offer a launcher that starts Spotify through `spicetify auto`, so the
    debug port is on."""
    exe = shutil.which("spicetify")

    if not exe or ask.check:
        return

    if not ask.ask(f'Make a "{SPOTIFY_LINK}" shortcut that starts Spotify '
                   "through `spicetify auto`?", default=True):
        return

    try:
        if WIN:
            where = _spotify_lnk(exe)
        elif MAC:
            where = _spotify_app(exe)
        else:
            where = _spotify_desktop(exe)
    except Exception as exc:                             # noqa: BLE001
        say(WARN, "Spotify shortcut", f"could not make it ({exc})",
            f"Make one by hand that runs:\n    \"{exe}\" auto")
        return

    say(OK, "Spotify shortcut", str(where),
        "Start Spotify from this one, not the usual icon, so the debug\n"
        "port is on.")


def _spotify_desktop(exe: str) -> pathlib.Path:
    apps = pathlib.Path.home() / ".local" / "share" / "applications"

    apps.mkdir(parents=True, exist_ok=True)

    out = apps / "spotify-debug-port.desktop"

    out.write_text(
        "[Desktop Entry]\n"
        "Type=Application\n"
        f"Name={SPOTIFY_LINK}\n"
        "Comment=Spotify started by Spicetify, so Mild Lyrics can read it\n"
        f'Exec="{exe}" auto\n'
        "Icon=spotify-client\n"
        "Terminal=false\n"
        "Categories=Audio;Music;Player;AudioVideo;\n", encoding="utf-8")
    out.chmod(0o755)
    for cmd in (["update-desktop-database", str(apps)], ["kbuildsycoca6"],
                ["kbuildsycoca5"]):
        try:
            subprocess.run(cmd, capture_output=True, timeout=30)
        except Exception:                                # noqa: BLE001
            pass

    return out


def _spotify_app(exe: str) -> pathlib.Path:
    bundle = pathlib.Path.home() / "Applications" / f"{SPOTIFY_LINK}.app"

    (bundle / "Contents" / "MacOS").mkdir(parents=True, exist_ok=True)
    (bundle / "Contents" / "Info.plist").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
        '"http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
        '<plist version="1.0"><dict>\n'
        f"  <key>CFBundleName</key><string>{SPOTIFY_LINK}</string>\n"
        "  <key>CFBundleIdentifier</key>"
        "<string>dev.mild-lyrics.spotify-debug</string>\n"
        "  <key>CFBundleExecutable</key><string>spotify-debug</string>\n"
        "  <key>CFBundlePackageType</key><string>APPL</string>\n"
        "</dict></plist>\n", encoding="utf-8")

    run = bundle / "Contents" / "MacOS" / "spotify-debug"

    run.write_text(f'#!/bin/sh\nexec "{exe}" auto\n', encoding="utf-8")
    run.chmod(0o755)
    return bundle


def _spotify_lnk(exe: str) -> str:
    """A desktop .lnk through PowerShell, its window kept minimised."""
    q = lambda v: str(v).replace("'", "''")          # noqa: E731
    script = (
        "$ErrorActionPreference = 'Stop'\n"
        "$desk = [Environment]::GetFolderPath('Desktop')\n"
        "if (-not (Test-Path $desk)) { $desk = $env:USERPROFILE }\n"
        f"$link = Join-Path $desk '{q(SPOTIFY_LINK)}.lnk'\n"
        "$s = (New-Object -ComObject WScript.Shell).CreateShortcut($link)\n"
        f"$s.TargetPath = '{q(exe)}'\n"
        "$s.Arguments = 'auto'\n"
        "$s.WindowStyle = 7\n"
        "$spot = Join-Path $env:APPDATA 'Spotify\\Spotify.exe'\n"
        "if (Test-Path $spot) { $s.IconLocation = \"$spot,0\" }\n"
        "$s.Save()\n"
        "Write-Output $link\n")
    got = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
        capture_output=True, text=True, timeout=40)

    if got.returncode != 0 or not got.stdout.strip():
        why = (got.stderr or got.stdout or "no output").strip().splitlines()

        raise RuntimeError(why[0] if why else "PowerShell refused")

    return got.stdout.strip()


def save_settings(cfg: pathlib.Path, values: dict) -> None:
    """The player's gui.json written beside itself and moved over, the one before kept as .bak: a
    stop halfway would have lost every setting."""
    cfg.parent.mkdir(parents=True, exist_ok=True)
    if cfg.exists():
        shutil.copyfile(cfg, cfg.with_suffix(".json.bak"))

    new = cfg.with_suffix(".json.new")

    new.write_text(json.dumps(values, indent=2), encoding="utf-8", newline="\n")
    os.replace(new, cfg)


def open_spotify_setting(ask: "Asker") -> None:
    """Ask whether Mild Lyrics should start Spotify (Player -> Open Spotify)
    and write the answer into the window's settings."""
    if not shutil.which("spicetify"):
        return

    try:
        sys.path.insert(0, str(ROOT / "mild-lyrics"))

        import lyric_sources as LS

        cfg = LS.config_root() / "gui.json"
    except Exception as exc:                             # noqa: BLE001
        say(WARN, "Open Spotify", f"could not find the settings ({exc})")
        return

    try:
        got = json.loads(cfg.read_text(encoding="utf-8"))
        got = got if isinstance(got, dict) else {}
    except FileNotFoundError:
        got = {}
    except Exception as exc:                             # noqa: BLE001
        say(WARN, "Open Spotify", f"could not read {cfg} ({exc})")
        return

    if got.get("open_spotify"):
        say(OK, "Open Spotify", "on -- Mild Lyrics starts Spotify with it")
        return

    if not ask.ask("Open Spotify (through `spicetify auto`, so the debug port "
                   "is on) whenever Mild Lyrics starts?", default=True):
        return

    got["open_spotify"] = True

    try:
        save_settings(cfg, got)
    except Exception as exc:                             # noqa: BLE001
        say(WARN, "Open Spotify", f"could not save it ({exc})")
        return

    say(OK, "Open Spotify", "on -- change it under Player in the settings")


def check_programs(python: pathlib.Path, extra: list[str],
                   can_install: bool, ask: Asker,
                   apps: frozenset = frozenset(("lyrics", "editor")),
                   picks: set[str] | None = None) -> None:
    """The programs this project runs rather than imports; installs offered
    only where no password is needed. yt-dlp also through pip."""
    mgr = package_manager()

    for exe, info in PROGRAMS.items():
        if info.get("app", "both") not in apps | {"both"}:
            continue

        if picks is not None and exe not in picks:
            if not shutil.which(exe):
                print(f"[{SKIP}] {exe}  left out")

            continue

        found = shutil.which(exe)

        if found:
            say(OK, exe, found)
            continue

        if exe == "yt-dlp":
            # pip's yt-dlp.exe lands in a Scripts folder Windows seldom has on
            # PATH. The app looks there and runs the module through Python
            # too (local_align.ytdlp), so a module that imports IS installed.
            try:
                got = subprocess.run(
                    [str(python), "-c",
                     "import yt_dlp.version as v; print(v.__version__)"],
                    capture_output=True, text=True, timeout=60)
            except Exception:                    # noqa: BLE001
                got = None

            if got is not None and got.returncode == 0:
                say(OK, exe, f"{got.stdout.strip()}, as a module of this "
                             "Python (not on PATH; the app finds it there)")
                continue

        name, cmd, pkg, line = "", [], "", ""

        if mgr:
            name, cmd = mgr
            pkg = info["names"].get(name, exe)
            line = " ".join([*cmd, pkg])

        pip_line = (f"{python} -m pip install {' '.join(extra)} "
                    f"{info['pip']}".replace("  ", " ")
                    if info.get("pip") else "")

        say(WARN, exe, "not on PATH",
            f"Only needed for {info['what']}:\n"
            + "".join(f"    {x}\n" for x in (line, pip_line) if x)
            + ("" if line else
               "    (no package manager here this knows how to name it in)"))
        if info.get("pip") and can_install and ask.ask(
                f"Install {info['pip']} with pip now?", default=True):
            if install(python, [info["pip"]], extra):
                back = shutil.which(exe)

                say(OK if back else WARN, exe,
                    back or "installed, but not on PATH yet -- pip put it in\n"
                            "a scripts directory this shell has not looked in.")

            continue

        if not line or cmd[0] == "sudo":
            continue

        if ask.ask(f"Run {name} for {exe} now?", default=picks is not None):
            if name == "winget":
                pkg = [pkg, "--accept-source-agreements",
                       "--accept-package-agreements"]

            try:
                spawn([*cmd, *([pkg] if isinstance(pkg, str) else pkg)])
            except Exception as exc:                        # noqa: BLE001
                say(WARN, exe, f"{name} would not run ({exc})")
            else:
                back = shutil.which(exe)

                say(OK if back else WARN, exe,
                    back or "still not on PATH -- a new terminal may be "
                            "needed for PATH to catch up")


# -- does the window actually open -----------------------------------------


_QT_TEST = r'''
import sys
from PyQt6.QtWidgets import QApplication
app = QApplication(sys.argv)
print(app.platformName() or "?")
'''


def check_qt_opens(python: pathlib.Path) -> None:
    """Whether Qt can start here (the xcb plugin's libraries), checked with no
    window shown."""
    got = subprocess.run([str(python), "-c", _QT_TEST],
                         capture_output=True, text=True)

    if got.returncode == 0:
        say(OK, "Qt opens", f"platform plugin: {got.stdout.strip()}")
        return

    why = (got.stderr or got.stdout or "").strip().splitlines()
    headless = not WIN and not MAC and not os.environ.get("DISPLAY") \
        and not os.environ.get("WAYLAND_DISPLAY")

    if headless:
        say(WARN, "Qt opens", "no display on this session",
            "Not a broken install: there is no DISPLAY or WAYLAND_DISPLAY\n"
            "here, so Qt has no screen to open on. Run this again from the\n"
            "desktop session the app will be used in.")
        return

    say(BAD, "Qt opens", "PyQt6 imports, and cannot start",
        "\n".join(why[-4:]) + "\n"
        "The Python side is installed; what is missing is underneath it.\n"
        + ("On Debian and Ubuntu the usual answer is:\n"
           "    sudo apt install libxcb-cursor0 libxkbcommon-x11-0\n"
           "and QT_DEBUG_PLUGINS=1 names the library it could not find."
           if LINUX else
           "Reinstalling PyQt6 is the first thing to try:\n"
           f"    {python} -m pip install --force-reinstall PyQt6"))


# -- the run ---------------------------------------------------------------


def choose_python(args, ask: Asker) -> pathlib.Path | None:
    """Which interpreter to check and install against: the active venv, a new
    one if asked, one found in the project, else this Python."""
    here = pathlib.Path(sys.executable)

    if in_venv(here):
        say(OK, "Environment", f"already in a virtual environment ({sys.prefix})")
        return here

    if args.venv:
        venv = pathlib.Path(args.venv) if isinstance(args.venv, str) \
            else ROOT / ".venv"

        if not venv_python(venv).exists():
            return make_venv(venv)

        say(OK, "Environment", f"using the one already at {venv}")
        return venv_python(venv)

    found = [p for p in sorted(ROOT.glob(".venv*")) if venv_python(p).exists()]

    if found:
        say(WARN, "Environment", f"this project has {found[0].name}",
            "A check run against the system Python on a machine that keeps\n"
            "this project's packages in there reports a pile of missing\n"
            "packages that are not missing.")
        if ask.ask(f"Check {found[0].name} rather than this Python?",
                   default=True):
            return venv_python(found[0])

    say(OK, "Environment", f"checking {here}")
    return here


PYLIBS = ROOT / "pylibs"
# Pure-Python (or abi3) groups that can live in PYLIBS outside a venv.
TARGETABLE = {"words", "multiplayer", "japanese", "remote-qr"}


def install_plan(python: pathlib.Path, args,
                 ask: Asker) -> tuple[pathlib.Path, list[str]] | None:
    """The extra pip arguments this machine needs, or None if it cannot install
    (externally managed, with no venv)."""
    if in_venv(python):
        return python, []

    if not managed(python):
        # Windows and python.org builds: pip could write here, so the venv
        # is a choice rather than the only way, and --user is the fallback.
        say(OK, "Install target", "this Python, or a virtual environment",
            "A virtual environment in the project keeps these packages apart\n"
            "from anything else on this Python. The launchers use it on their\n"
            "own once it is there.")

        got = offer_venv(ask)

        return (got, []) if got else (python, ["--user"])

    if args.break_system_packages:
        say(WARN, "Install target", "the system Python, as asked",
            "--break-system-packages was passed. pip will write into the\n"
            "directory the distribution manages; its own packages and this\n"
            "install can now overwrite one another.")
        return python, ["--break-system-packages"]

    say(WARN, "Install target", "this Python belongs to the operating system",
        "It is marked externally managed (PEP 668), so pip will not write\n"
        "into it -- `pip install --user` is refused here too. Either let this\n"
        "make a virtual environment in the project, or install the packages\n"
        "through the distribution and run this again.")

    got = offer_venv(ask)

    return (got, []) if got else None


def offer_venv(ask: Asker) -> pathlib.Path | None:
    """Ask to make the project's .venv; its interpreter, or None if declined."""
    if not ask.ask("Make a virtual environment in the project and use it?",
                   default=True):
        return None

    got = make_venv(ROOT / ".venv")

    if got:
        print(f"\n    From here on the app runs with {got}.\n"
              "    mild-lyrics.pyw and ttml-editor.pyw restart themselves in "
              "it, so shortcuts\n    and double-clicks reach it whichever "
              "Python they start.\n")

    return got


# -- taking it back out ----------------------------------------------------
# What --uninstall walks and why it stops where it does:
# docs/notes/mild-setup.md.


_FOOTPRINT = r'''
import json, re, site, sys
from importlib import metadata as md

def norm(n):
    return re.sub(r"[-_.]+", "-", n).lower()

out = {"prefix": sys.prefix, "base": sys.base_prefix, "dists": {}}
try:
    out["user"] = site.getusersitepackages()
except Exception:
    out["user"] = ""
for d in md.distributions():
    name = d.metadata["Name"] or ""
    if not name or norm(name) in out["dists"]:
        continue
    needs = []
    for r in d.requires or []:
        if re.search(r"extra\s*==", r):
            continue
        m = re.match(r"\s*([A-Za-z0-9][A-Za-z0-9._-]*)", r)
        if m:
            needs.append(norm(m.group(1)))
    try:
        size = sum(f.size or 0 for f in d.files or [])
    except Exception:
        size = 0
    out["dists"][norm(name)] = {"name": name, "version": d.version,
                                "where": str(d.locate_file("")),
                                "size": size, "needs": needs}
print(json.dumps(out))
'''

KEEP_ALWAYS = {"pip", "setuptools", "wheel"}
REMOVE_CMD = {"brew": ["brew", "uninstall"],
              "winget": ["winget", "uninstall", "-e", "--id"]}
EXTRAS = ("yt-dlp", "weights", "shortcuts", "spotify-shortcut", "debug-port",
          "open-spotify", "venv")
PLACES = {"venv": "virtual environment", "pylibs": "pylibs",
          "user": "user site-packages", "system": "system"}


def _norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _mb(size: int) -> str:
    return f"{size / GB:.1f} GB" if size >= GB else f"{size / 1024 ** 2:.0f} MB"


def _under(path, root) -> bool:
    try:
        return bool(root) and pathlib.Path(path).resolve().is_relative_to(
            pathlib.Path(root).resolve())
    except (OSError, ValueError):
        return False


def footprint(python: pathlib.Path) -> dict | None:
    """Every distribution `python` sees (pylibs included), each with its place."""
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(
        x for x in (env.get("PYTHONPATH", ""), str(PYLIBS)) if x)

    try:
        got = subprocess.run([str(python), "-c", _FOOTPRINT], env=env,
                             capture_output=True, text=True, timeout=120)
        fp = json.loads(got.stdout)
    except Exception:                                    # noqa: BLE001
        return None

    for d in fp["dists"].values():
        d["place"] = ("pylibs" if _under(d["where"], PYLIBS) else
                      "venv" if fp["prefix"] != fp["base"]
                      and _under(d["where"], fp["prefix"]) else
                      "user" if _under(d["where"], fp["user"]) else "system")

    return fp


def removal(fp: dict, roots: set[str],
            keep: set[str]) -> tuple[set[str], set[str], dict[str, str]]:
    """(roots to remove, what they pulled in that nothing staying needs, root -> who holds it).

    A package something staying requires is held back, root or not; `keep` is
    never taken as a dependency.
    """
    dists = fp["dists"]
    drop = {r for r in roots if r in dists and dists[r]["place"] != "system"}
    deps, todo = set(), list(drop)

    while todo:
        for dep in dists[todo.pop()]["needs"]:
            if dep in dists and dep not in drop | deps | keep | KEEP_ALWAYS \
                    and dists[dep]["place"] != "system":
                deps.add(dep)
                todo.append(dep)

    held: dict[str, str] = {}

    while True:
        going = drop | deps
        users: dict[str, str] = {}

        for name, d in dists.items():
            if name not in going:
                for dep in d["needs"]:
                    users.setdefault(dep, name)

        stay = {n for n in going if n in users}

        if not stay:
            return drop, deps, held

        held.update((n, users[n]) for n in stay if n in roots)
        drop -= stay
        deps -= stay


def _drop_pylibs(names: set[str]) -> None:
    """Delete these distributions from PYLIBS by their RECORD (pip cannot)."""
    base = PYLIBS.resolve()

    for info in sorted(PYLIBS.glob("*.dist-info")):
        try:
            meta = (info / "METADATA").read_text(encoding="utf-8",
                                                 errors="replace")
            rows = list(csv.reader(
                (info / "RECORD").read_text(encoding="utf-8").splitlines()))
        except OSError:
            continue

        m = re.search(r"^Name:\s*(\S+)", meta, re.M)

        if not m or _norm(m.group(1)) not in names:
            continue

        tops = set()

        for row in rows:
            if not row:
                continue

            rel = pathlib.PurePath(row[0])
            path = (PYLIBS / rel).resolve()

            if not path.is_relative_to(base):
                # --target moves scripts to pylibs/bin; RECORD still names
                # them where pip first wrote them.
                if rel.parent.name != "bin":
                    continue

                path = base / "bin" / rel.name

            if path.is_relative_to(info.resolve()):
                continue

            if path.is_file() or path.is_symlink():
                path.unlink(missing_ok=True)
                tops.add(path.relative_to(base).parts[0])

        shutil.rmtree(info, ignore_errors=True)
        for top in tops:
            d = PYLIBS / top

            if not d.is_dir():
                continue

            inside = sorted([d, *d.rglob("*")], key=lambda p: len(p.parts),
                            reverse=True)

            for sub in inside:
                if sub.name == "__pycache__" and sub.is_dir():
                    shutil.rmtree(sub, ignore_errors=True)

            for sub in inside:
                try:
                    sub.rmdir()
                except OSError:
                    pass


def _remove(python: pathlib.Path, fp: dict, names: set[str]) -> bool:
    """Take `names` out of wherever `python` has them; False if pip balked."""
    by: dict[str, list[str]] = {}

    for n in names:
        by.setdefault(fp["dists"][n]["place"], []).append(fp["dists"][n]["name"])

    ok = True

    if "pylibs" in by:
        print(f"\n    deleting from {PYLIBS}: {' '.join(sorted(by['pylibs']))}")
        _drop_pylibs({_norm(n) for n in by["pylibs"]})

    for place in ("venv", "user"):
        if place not in by:
            continue

        extra = (["--break-system-packages"]
                 if place == "user" and managed(python) else [])
        cmd = [str(python), "-m", "pip", "uninstall", "-y", *extra,
               *sorted(by[place])]

        print("\n    " + " ".join(cmd) + "\n")
        try:
            ok = spawn(cmd) == 0 and ok
        except KeyboardInterrupt:
            print("\n    stopped.")
            return False

    return ok


def _targets(args) -> list[pathlib.Path]:
    """The interpreters setup may have installed into: the venv, and this one."""
    here = pathlib.Path(sys.executable)
    venv = pathlib.Path(args.venv) if isinstance(args.venv, str) \
        else ROOT / ".venv"
    out = [venv_python(venv)] if venv_python(venv).exists() else []

    if not out or not _under(sys.prefix, venv):
        out.append(here)

    return out


def _desktop_files(stems: list[str], must: str) -> list[pathlib.Path]:
    """Linux launchers by name, only the ones that mention `must`."""
    apps = pathlib.Path.home() / ".local" / "share" / "applications"
    found = []

    for stem in stems:
        f = apps / f"{stem}.desktop"

        try:
            if must in f.read_text(encoding="utf-8", errors="replace"):
                found.append(f)
        except OSError:
            pass

    return found


def _mac_bundles(names: list[str], must: str) -> list[pathlib.Path]:
    """~/Applications bundles by name whose launch script mentions `must`."""
    found = []

    for name in names:
        b = pathlib.Path.home() / "Applications" / f"{name}.app"

        for run in (b / "Contents" / "MacOS").glob("*"):
            try:
                if must in run.read_text(encoding="utf-8", errors="replace"):
                    found.append(b)
                    break
            except OSError:
                pass

    return found


def _win_links(names: list[str], must: str, delete: bool) -> list[str]:
    """Desktop .lnk files by name whose target or arguments mention `must`."""
    q = lambda v: str(v).replace("'", "''")          # noqa: E731
    script = (
        "$ErrorActionPreference = 'Stop'\n"
        "$desk = [Environment]::GetFolderPath('Desktop')\n"
        "if (-not (Test-Path $desk)) { $desk = $env:USERPROFILE }\n"
        "$sh = New-Object -ComObject WScript.Shell\n"
        f"foreach ($n in @({', '.join(repr(q(n)) for n in names)})) {{\n"
        "  $l = Join-Path $desk \"$n.lnk\"\n"
        "  if (-not (Test-Path -LiteralPath $l)) { continue }\n"
        "  $s = $sh.CreateShortcut($l)\n"
        "  $t = ($s.TargetPath + ' ' + $s.Arguments).ToLower()\n"
        f"  if (-not $t.Contains('{q(must.lower())}')) {{ continue }}\n"
        + ("  Remove-Item -LiteralPath $l\n" if delete else "")
        + "  Write-Output $l\n}\n")

    try:
        got = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True, text=True, timeout=40)
    except Exception:                                    # noqa: BLE001
        return []

    return [x.strip() for x in got.stdout.splitlines() if x.strip()]


def _links(names: dict[str, str], must: str):
    """(what was found, a function that deletes it) for shortcuts by name.

    `names` maps the Linux .desktop stem to the display name used elsewhere.
    """
    if WIN:
        found = _win_links(list(names.values()), must, delete=False)

        return found, lambda: _win_links(list(names.values()), must, True)

    paths = (_mac_bundles(list(names.values()), must) if MAC
             else _desktop_files(list(names), must))

    def drop():
        for p in paths:
            shutil.rmtree(p) if p.is_dir() else p.unlink(missing_ok=True)

        return [str(p) for p in paths]

    return [str(p) for p in paths], drop


def _weights() -> list[pathlib.Path]:
    """demucs' downloaded models: <sig>-<hash>.th in torch's hub cache."""
    home = os.environ.get("TORCH_HOME") or str(pathlib.Path(
        os.environ.get("XDG_CACHE_HOME") or pathlib.Path.home() / ".cache")
        / "torch")
    hub = pathlib.Path(home) / "hub" / "checkpoints"

    return [p for p in sorted(hub.glob("*.th"))
            if re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{8}\.th", p.name)]


def _tree_size(root: pathlib.Path) -> int:
    total = 0

    for dirpath, _dirs, files in os.walk(root):
        for f in files:
            try:
                total += os.lstat(os.path.join(dirpath, f)).st_size
            except OSError:
                pass

    return total


class Removal:
    """What setup can put on this machine, offered back out a thing at a time (--uninstall)."""

    def __init__(self, args, ask: Asker) -> None:
        self.args, self.ask = args, ask
        self.named = set(args.uninstall)
        self.pythons = [(p, fp) for p in _targets(args) if (fp := footprint(p))]
        self.gone: set[str] = set()         # group keys and extras removed this run
        self.removed_any = self.piped = False

    def offered(self, key: str) -> bool:
        return not self.named or key in self.named

    def keep_names(self) -> set[str]:
        out = {_norm(d.pip) for g in GROUPS if g.key not in self.gone
               for d in g.deps}

        if "yt-dlp" not in self.gone:
            out.add("yt-dlp")

        return out

    def offer(self, key: str, title: str, roots: set[str], warn: str = "") -> None:

        plans, size, shown, held, system = [], 0, [], {}, []
        seen: set[tuple[str, str]] = set()     # pylibs is seen by every python
        keep = self.keep_names() - roots

        for python, fp in self.pythons:
            drop, deps, why = removal(fp, roots, keep)
            drop = {n for n in drop if (fp["dists"][n]["place"], n) not in seen}
            deps = {n for n in deps if (fp["dists"][n]["place"], n) not in seen}

            held.update(why)
            system += [fp["dists"][n]["name"] for n in roots
                       if n in fp["dists"]
                       and fp["dists"][n]["place"] == "system"]
            if not drop:
                continue

            plans.append((python, fp, drop | deps))
            for n in drop | deps:
                d = fp["dists"][n]

                size += d["size"]
                if d["place"] == "pylibs":
                    seen.add(("pylibs", n))

            shown += [f"{fp['dists'][n]['name']} "
                      f"({PLACES[fp['dists'][n]['place']]})"
                      for n in sorted(drop)]
            if deps:
                shown.append(f"and {len(deps)} it brought in that nothing "
                             "else here needs: " + ", ".join(
                                 fp["dists"][n]["name"] for n in sorted(deps)))

        for n, by in sorted(held.items()):
            say(OK, f"{title}: {n}", f"stays -- {by} needs it")

        for n in sorted(set(system)):
            say(OK, f"{title}: {n}", "the system's, left alone")

        if not plans:
            return

        say(WARN, title, f"{_mb(size)} removable")
        wrap("; ".join(shown) + ".")
        if any(fp["dists"][n]["place"] == "user"
               for _p, fp, names in plans for n in names):
            wrap("Some of these are in the user site-packages, which other "
                 "programs run by this Python can use too.")

        if warn:
            wrap(warn)

        if not self.ask.ask("Remove them?", default=key in self.named):
            print()
            return

        ok = True

        for python, fp, names in plans:
            ok = _remove(python, fp, names) and ok

            self.piped |= any(fp["dists"][n]["place"] != "pylibs" for n in names)

        self.removed_any = True

        self.gone.add(key)

        self.pythons[:] = [(p, footprint(p) or fp) for p, fp in self.pythons]
        left = sorted({fp["dists"][n]["name"] for _p, fp in self.pythons
                       for _q, _f, names in plans for n in names
                       if n in fp["dists"]
                       and fp["dists"][n]["place"] != "system"})

        if left or not ok:
            say(BAD, title, "not all of it went: " + (", ".join(left) or
                                                       "pip said so above"))
        else:
            say(OK, title, "removed")

        print()

    def packages(self) -> None:
        """Every group's packages."""
        for group in GROUPS:
            if not wanted(group) or not self.offered(group.key):
                continue

            roots = set()

            for d in group.deps:
                roots.add(_norm(d.pip))
                if d.instead:
                    roots.add(_norm(d.instead.split(".")[0]))

            self.offer(group.key, group.title, roots,
                       "Neither program starts without this." if group.need ==
                       "required" else "")

    def sing_python(self) -> None:
        """Sing's own interpreter."""
        if self.offered("sing") and SING_PY.is_dir():
            say(WARN, "Sing: its own Python", str(SING_PY))
            if self.ask.ask("Delete it?", default="sing" in self.named):
                shutil.rmtree(SING_PY, ignore_errors=True)

                self.removed_any = True

                say(OK, "Sing: its own Python", "deleted")

            print()

    def programs(self) -> None:
        """yt-dlp from pip; other programs are only named."""
        if self.offered("yt-dlp"):
            self.offer("yt-dlp", "yt-dlp", {"yt-dlp"})

            mgr = package_manager()

            for exe, info in PROGRAMS.items():
                found = shutil.which(exe)

                if not found or (exe == "yt-dlp" and any(
                        "yt-dlp" in fp["dists"] for _p, fp in self.pythons)):
                    continue

                # Only brew and winget can have been run by setup itself.
                line = (" ".join([*REMOVE_CMD[mgr[0]],
                                  info["names"].get(mgr[0], exe)])
                        if mgr and mgr[0] in REMOVE_CMD else "")

                say(OK, exe, f"{found}, left alone", line and
                    "Other programs may use it. If setup installed it and\n"
                    "nothing else wants it:\n    " + line)

    def weights(self) -> None:
        """demucs' downloaded models."""
        if self.offered("weights"):
            files = _weights()

            if files:
                say(WARN, "demucs weights",
                    f"{_mb(sum(f.stat().st_size for f in files))} in "
                    f"{files[0].parent}")
                if self.ask.ask("Delete them? They download again on the next "
                                "separation.", default="weights" in self.named):
                    for f in files:
                        f.unlink(missing_ok=True)

                    self.removed_any = True

                    say(OK, "demucs weights", "deleted")

    def shortcuts(self) -> None:
        """Both apps' launchers, and Spotify's."""
        if self.offered("shortcuts"):
            found, drop = _links({"mild-lyrics": "Mild Lyrics",
                                  "ttml-editor": "TTML Editor"}, str(ROOT))

            if found:
                say(WARN, "App shortcuts", "made by doctor.py",
                    "\n".join(found))
                if self.ask.ask("Delete them?", default="shortcuts" in self.named):
                    drop()

                    self.removed_any = True

                    say(OK, "App shortcuts", "deleted")

        if self.offered("spotify-shortcut"):
            found, drop = _links({"spotify-debug-port": SPOTIFY_LINK},
                                 "spicetify")

            if found:
                say(WARN, "Spotify shortcut", "\n".join(found))
                if self.ask.ask("Delete it?", default="spotify-shortcut" in self.named):
                    drop()

                    self.removed_any = True

                    say(OK, "Spotify shortcut", "deleted")

    def debug_port(self) -> None:
        """The flag in Spicetify's launch flags."""
        if self.offered("debug-port"):
            exe = shutil.which("spicetify")
            flags = ""

            if exe:
                try:
                    flags = (subprocess.run(
                        [exe, "config", "spotify_launch_flags"],
                        capture_output=True, text=True, timeout=20).stdout
                        or "").strip()
                except Exception:                            # noqa: BLE001
                    flags = ""

            if "remote-debugging-port" in flags:
                want = "|".join(x for x in flags.split("|")
                                if x and "remote-debugging-port" not in x)

                say(WARN, "Spotify debug port", flags,
                    f"Without it: {want or '(no launch flags)'}\n"
                    "Mild Lyrics reads Spotify's search, queue and visualiser\n"
                    "through this port; it may also have been there before setup.")
                if self.ask.ask("Take it out of Spicetify's launch flags?",
                                default="debug-port" in self.named):
                    try:
                        done = subprocess.run(
                            [exe, "config", "spotify_launch_flags", want],
                            capture_output=True, text=True, timeout=30)
                        ok = done.returncode == 0
                        why = (done.stderr or done.stdout or "").strip()[:200]
                    except Exception as exc:                 # noqa: BLE001
                        ok, why = False, str(exc)

                    if ok:
                        self.removed_any = True

                        say(OK, "Spotify debug port", "removed",
                            "It applies the next time Spicetify starts Spotify.")
                    else:
                        say(BAD, "Spotify debug port", "spicetify would not "
                            "take it", why + "\n`spicetify -c` names the config "
                            "file; spotify_launch_flags is in it.")

    def open_spotify(self) -> None:
        """The player's own Open Spotify setting."""
        if self.offered("open-spotify") and shutil.which("spicetify"):
            try:
                sys.path.insert(0, str(ROOT / "mild-lyrics"))

                import lyric_sources as LS

                cfg = LS.config_root() / "gui.json"
                got = json.loads(cfg.read_text(encoding="utf-8"))
            except Exception:                                # noqa: BLE001
                got = {}

            if isinstance(got, dict) and got.get("open_spotify"):
                say(WARN, "Open Spotify", "on -- Mild Lyrics starts Spotify")
                if self.ask.ask("Turn it off?", default="open-spotify" in self.named):
                    got["open_spotify"] = False

                    try:
                        save_settings(cfg, got)

                        self.removed_any = True

                        say(OK, "Open Spotify", "off")
                    except Exception as exc:                 # noqa: BLE001
                        say(BAD, "Open Spotify", f"could not save it ({exc})")

    def venv(self) -> None:
        """The virtual environment itself."""
        venv = pathlib.Path(self.args.venv) if isinstance(self.args.venv, str) \
            else ROOT / ".venv"

        if self.offered("venv") and venv_python(venv).exists():
            inside = _under(sys.prefix, venv)

            say(WARN, "Virtual environment", f"{_mb(_tree_size(venv))} at {venv}",
                "Everything installed into it goes with it, and the launchers\n"
                "go back to starting whichever Python runs them.")
            if inside and WIN:
                say(WARN, "Virtual environment", "this is running from it",
                    "Windows will not delete it from inside. Run this again\n"
                    "with the system Python:  py -3 mild-setup.py --uninstall venv")
            elif self.ask.ask("Delete it?", default="venv" in self.named):
                shutil.rmtree(venv, ignore_errors=True)

                self.removed_any = True

                say(BAD if venv.exists() else OK, "Virtual environment",
                    "not all of it could be deleted" if venv.exists()
                    else "deleted")


def uninstall(args, ask: Asker) -> int:
    """Offer back out each thing setup can put on this machine; Enter keeps it."""
    named = set(args.uninstall)
    known = {g.key for g in GROUPS} | set(EXTRAS)

    if named - known:
        print(f"Not something setup installs: {', '.join(sorted(named - known))}"
              f"\nOne of: {', '.join(g.key for g in GROUPS)}, "
              f"{', '.join(EXTRAS)}")
        return 2

    print("Mild Lyrics setup, removing  --  "
          + ("Windows" if WIN else "macOS" if MAC else platform.system()))
    print(f"{ROOT}\n")
    wrap("Each thing setup can install is offered back out, one at a time. "
         "Nothing goes without a yes: Enter keeps it, and --yes removes only "
         "what is named, as in  --uninstall vocals --yes.", first="", rest="")
    print()

    out = Removal(args, ask)

    out.packages()
    out.sing_python()
    out.programs()
    out.weights()
    out.shortcuts()
    out.debug_port()
    out.open_spotify()
    out.venv()

    print()
    if out.piped:
        print("pip keeps the wheels it downloaded; to free those too:\n"
              f"    {out.pythons[0][0]} -m pip cache purge")

    if not out.removed_any:
        print("Nothing was removed.")

    return 1 if _fails else 0


def missing_rows(python: pathlib.Path, rows: dict[str, dict],
                 group: Group) -> list[Dep]:
    """`group`'s deps that do not work, quietly (report() without the lines)."""
    out = []

    for d in group.deps:
        row, other = rows.get(d.module, {}), rows.get(d.instead, {}) if d.instead else {}

        if other.get("ok") and not row.get("ok"):
            continue

        if not row.get("ok") or row.get("broke"):
            out.append(d)

    return out


def has_feature(group: Group, rows: dict[str, dict]) -> bool:
    """Whether some package only `group` uses already works: the feature was set up once."""
    shared = {d.pip for g in GROUPS if g is not group for d in g.deps}

    return any(rows.get(d.module, {}).get("ok") or rows.get(d.instead, {}).get("ok")
               for d in group.deps if d.pip not in shared)


def install_target(python: pathlib.Path) -> tuple[str, list[str]]:
    """Where --add puts packages for the Python running the app: ("venv"|"user"|"pylibs", pip args)."""
    if in_venv(python):
        return "venv", []

    if not managed(python):
        return "user", ["--user"]

    return "pylibs", ["--target", str(PYLIBS)]


def missing_report(apps: frozenset) -> dict:
    """The optional features this Python lacks, for the app's after-update offer (--missing)."""
    python = pathlib.Path(sys.executable)
    groups = [g for g in GROUPS if wanted(g) and g.need in ("wanted", "optional")
              and (g.app == "both" or g.app in apps)]
    deps = tuple({d.module: d for g in groups for d in g.deps}.values())
    rows = probe(python, deps)
    where, _extra = install_target(python)
    pip_ok = subprocess.run([str(python), "-m", "pip", "--version"],
                            capture_output=True, text=True).returncode == 0
    out = []

    for g in groups:
        broken = missing_rows(python, rows, g)

        if not broken:
            continue

        if where == "pylibs" and g.key not in TARGETABLE:
            can = False
        else:
            can = pip_ok

        items = [{"id": f"{g.key}:{d.pip}", "pip": d.pip, "what": d.what} for d in broken]

        for i in items:
            if can and i["pip"] in ORT_PIPS and has_build(python, i["pip"]) is False:
                i["show"] = f"{i['pip']} on a Python of its own (none built for {platform.python_version()})"

        out.append({"key": g.key, "title": g.title, "use": g.use or g.why, "why": g.why,
                    "can": can, "items": items})

    try:
        was = json.loads((ROOT / PICKS_FILE).read_text(encoding="utf-8"))
        offered = sorted(set(was.get("offered", [])) - set(was.get("picked", [])))
    except Exception:                                    # noqa: BLE001
        offered = []

    return {"python": str(python), "where": where, "pip": pip_ok,
            "declined": offered, "groups": out}


def add_features(ids: list[str]) -> int:
    """Install exactly `ids` (group:pip) into this Python, unasked, and keep the installer's picks
    file in step (--add)."""
    python = pathlib.Path(sys.executable)
    where, extra = install_target(python)
    by_id = {f"{g.key}:{d.pip}": (g, d) for g in GROUPS if wanted(g) for d in g.deps}
    want = [by_id[i] for i in ids if i in by_id]

    if where == "pylibs":
        want = [(g, d) for g, d in want if g.key in TARGETABLE]

    pips = list(dict.fromkeys(d.pip for _g, d in want))

    if not pips:
        print("nothing to install")
        return 1

    # Installed but failing to import (winrt namespaces built against a newer
    # winrt-runtime: AttributeError _C_API) is "already satisfied" to plain pip.
    before = probe(python, tuple(d for _g, d in want))
    stale = [d.pip for _g, d in want if not before.get(d.module, {}).get("ok")
             and not before.get(d.module, {}).get("why", "").startswith(
                 ("not installed", "ModuleNotFoundError"))]

    if stale:
        if any(x.startswith("winrt-") for x in pips):
            pips.insert(0, "winrt-runtime")

        extra = [*extra, "--upgrade"]

        print(f"upgrading, {', '.join(stale)} installed but not importing", flush=True)

    print(f"installing {', '.join(pips)} into "
          + {"venv": "this virtual environment", "user": "your user site",
             "pylibs": "the project's pylibs folder"}[where], flush=True)
    if not install(python, pips, extra):
        return 1

    again = probe(python, tuple(d for _g, d in want))
    bad = [d.pip for _g, d in want if not again.get(d.module, {}).get("ok")]

    for _g, d in want:
        row = again.get(d.module, {})

        print(f"{d.pip}: " + ("works " + row.get("version", "") if row.get("ok")
                              else row.get("why", "does not import")), flush=True)

    note_offer(ids, [i for i in ids if by_id.get(i) and by_id[i][1].pip not in bad])
    return 1 if bad else 0


def note_offer(offered: list[str], picked: list[str]) -> None:
    """Merge an offer the app made into the installer's picks file, so a repair starts there."""
    path = ROOT / PICKS_FILE

    if not path.is_file():
        return

    try:
        was = json.loads(path.read_text(encoding="utf-8"))
        new = {"offered": sorted(set(was.get("offered", [])) | set(offered)),
               "picked": sorted((set(was.get("picked", [])) - set(offered)) | set(picked))}
        text = json.dumps(new)

        path.write_text(text, encoding="utf-8")
    except Exception:                                    # noqa: BLE001
        pass


def _arguments() -> argparse.Namespace:
    ap = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)

    ap.add_argument("-n", "--check", action="store_true",
                    help="report only; never install anything and never ask")
    ap.add_argument("-y", "--yes", action="store_true",
                    help="take the answer in CAPS at every prompt without "
                         "asking, which installs everything missing but the "
                         "heavy group -- that one is asked for by name, with "
                         "--heavy, and running doctor or a system package "
                         "manager is still left alone")
    ap.add_argument("--heavy", action="store_true",
                    help="allow the vocal-separation group (torch, demucs "
                         "and what they bring) to be installed. With --yes "
                         "it installs without asking")
    ap.add_argument("--venv", nargs="?", const=True, metavar="PATH",
                    help="check and install into a virtual environment, made "
                         "if it is not there (default .venv in the project). "
                         "Without it, making .venv is asked before installing. "
                         "The launchers restart themselves in .venv; on "
                         "Windows that is untested")
    ap.add_argument("--for", dest="for_", choices=("lyrics", "editor", "both"),
                    help="set up only Mild Lyrics, only the TTML Editor, or "
                         "both. Asked when not given (both with --yes or "
                         "--check)")
    ap.add_argument("--no-doctor", action="store_true",
                    help="end without offering doctor.py; the installers "
                         "(install.ps1, install.sh) make the shortcuts "
                         "themselves")
    ap.add_argument("--catalogue", nargs="?", const="json",
                    choices=("json", "zenity", "zenity-apps"),
                    help="print what an install can include here, by "
                         "category, for the installers' checklists, and stop")
    ap.add_argument("--last", metavar="FILE",
                    help="with --catalogue or --choose: start from the picks "
                         f"an earlier install saved ({PICKS_FILE})")
    ap.add_argument("--choose", metavar="FILE",
                    help="show that list as checkboxes in this terminal, "
                         "write the picks to FILE, and stop (exit 1 when "
                         "stopped)")
    ap.add_argument("--pick", metavar="IDS",
                    help="install exactly these, comma-separated ids from "
                         "--catalogue, without asking; the rest is left out")
    ap.add_argument("--break-system-packages", action="store_true",
                    help="on a distribution-managed Python, install into it "
                         "anyway. The alternative this offers instead is a "
                         "virtual environment")
    ap.add_argument("--uninstall", nargs="*", metavar="WHAT",
                    help="offer back out what setup installs, one thing at a "
                         "time, Enter keeping it. Name some to be asked about "
                         "only those (with --yes, removed without asking): "
                         + ", ".join(g.key for g in GROUPS) + ", "
                         + ", ".join(EXTRAS)
                         + ". With --check, only lists them")
    ap.add_argument("--missing", action="store_true",
                    help="print, as JSON, the optional features this Python lacks "
                         "(the app's after-update offer), and stop")
    ap.add_argument("--add", metavar="IDS",
                    help="install exactly these group:pip ids into this Python, "
                         "without asking, and stop")
    ap.add_argument("--declined", metavar="IDS",
                    help="note these ids as offered and not wanted, and stop")
    ap.add_argument("--update", action="store_true",
                    help="after an update: install what required features and "
                         "features already set up now need; leave new features "
                         "to the app's offer")

    return ap.parse_args()


def _asked_by_the_app(args) -> int | None:
    """--missing, --add and --declined: the app's own questions, answered; None for none of them."""
    if args.missing:
        apps = {"lyrics": {"lyrics"}, "editor": {"editor"}}.get(
            args.for_ or "", {"lyrics", "editor"})

        print(json.dumps(missing_report(frozenset(apps))))
        return 0

    if args.add is not None:
        return add_features([i for i in args.add.split(",") if i])

    if args.declined is not None:
        ids = [i for i in args.declined.split(",") if i]

        note_offer(ids, [])
        return 0

    return None


def _lists(args, ask: Asker, cat: dict) -> int | None:
    """--catalogue and --choose: the installers' checklist; None for neither."""
    if args.catalogue:
        for_ = {"lyrics": {"lyrics"}, "editor": {"editor"}}.get(
            args.for_ or "", {"lyrics", "editor"})

        if args.catalogue == "json":
            print(json.dumps(cat, indent=1))
        elif args.catalogue == "zenity-apps":
            on = {a["id"][4:] for a in cat["apps"] if a["on"]} or {"lyrics"}
            was = "both" if len(on) == 2 else next(iter(on))

            for key, label in (("both", "Mild Lyrics and the TTML Editor"),
                               ("lyrics", "Mild Lyrics only"),
                               ("editor", "TTML Editor only")):
                print("TRUE" if key == was else "FALSE", key, label, sep="\n")
        else:
            print("\n".join(zenity_rows(cat, frozenset(for_))))

        return 0

    if args.choose:
        got = choose(cat, choose_apps(args, ask) if args.for_ else None)

        if got is None:
            return 1

        pathlib.Path(args.choose).write_text(",".join(sorted(got)),
                                             encoding="utf-8")
        return 0

    return None


def _set_up(group: Group, python: pathlib.Path, args, ask: Asker, picks: set[str] | None,
            extra: list[str], have_pip: bool, target_only: bool) -> None:
    """One group checked, and what it lacks offered. `extra` is for pip; with `target_only` it may
    fill the project's own folder and nothing else."""
    if picks is not None:
        deps = tuple(d for d in group.deps
                     if f"{group.key}:{d.pip}" in picks)

        if not deps:
            print(f"[{SKIP}] {group.title}  left out")
            return

        group = dataclasses.replace(group, deps=deps)
    elif group.need == "heavy" and not args.heavy:
        return
    elif group.need == "opt-in":
        rows = probe(python, group.deps)

        if all(rows.get(d.module, {}).get("ok") for d in group.deps):
            report(group, rows)
        else:
            print(f"[{SKIP}] {group.title}  opt-in, not asked about here")

        return

    rows = probe(python, group.deps)

    if (args.update and group.need == "optional"
            and missing_rows(python, rows, group) and not has_feature(group, rows)):
        print(f"[{SKIP}] {group.title}  new here: Mild Lyrics offers it itself")
        return

    broken = report(group, rows)

    if broken and group.key == "winmedia":
        stale = old_winrt()

        if stale:
            say(BAD, "winmedia: winrt", f"the wrong package ({stale})",
                "A different, abandoned project owns the bare name on\n"
                "PyPI, and it takes the `winrt` name that the real\n"
                "projection puts its namespaces under -- so while it is\n"
                "installed none of the rows above can import, however\n"
                "many times they are installed. Take it off first:\n"
                "    pip uninstall winrt")

    into = extra

    if target_only and group.key in TARGETABLE:
        into = ["--target", str(PYLIBS)]
    elif not have_pip:
        return

    if not broken:
        return

    print()
    wrap(f"{group.title}: {group.why}")

    spell = group.need == "heavy"

    if spell:
        # Said before the question rather than after it, because this is
        # the one group whose cost is not the download: a machine with no
        # card separates a song in minutes, and somebody should get to
        # know that before the gigabytes rather than on the first song.
        wrap("It is several gigabytes, the model weights are a few "
             "hundred megabytes more on the first run, and with no "
             "NVIDIA card it separates on the CPU -- minutes a song "
             "rather than seconds. Nothing else in either program "
             "wants it.")

    if not ask.ask(f"Install {', '.join(d.pip for d in broken)}?",
                   default=not spell, spell_it=spell):
        print()
        return

    if not install(python, [d.pip for d in broken], into):
        say(BAD, f"{group.title}: install",
            "pip did not finish cleanly",
            "Its own output above says why. Nothing here retries it: a\n"
            "second identical attempt fails identically.")
        print()
        return

    _check_again(group, python, broken)


def _check_again(group: Group, python: pathlib.Path, broken: list[Dep]) -> None:
    """After an install: whether each package works now, taking back what was said of those that do."""
    print("    Installed. Asking a fresh interpreter whether it works:\n")

    again = probe(python, tuple(broken))

    for dep in broken:
        row = again.get(dep.module, {})

        if row.get("ok") and not row.get("broke"):
            _fails[:] = [f for f in _fails
                         if f != f"{group.title}: {dep.pip}"]
            _warns[:] = [w for w in _warns
                         if w != f"{group.title}: {dep.pip}"]

            say(OK, f"{group.title}: {dep.pip}",
                " ".join(x for x in (row.get("version", ""),
                                     row.get("note", "")) if x)
                or "installed and imports")
        else:
            say(BAD, f"{group.title}: {dep.pip}",
                "installed, and still does not work",
                (row.get("crash") and
                 "pip put it there and importing it kills the "
                 "interpreter.\nThis wheel is wrong for this machine; the "
                 "package is not\nthe problem and reinstalling it will "
                 "not change this.")
                or row.get("broke") or row.get("why", ""))

    print()


def _last_words(python: pathlib.Path, apps: frozenset, args, ask: Asker) -> None:
    """What is left to do, how to start, and doctor.py offered."""
    if _fails:
        print(f"{len(_fails)} thing(s) need attention: "
              f"{', '.join(dict.fromkeys(_fails))}")
    elif _warns:
        print("Nothing is missing that either program needs. Left with a "
              "warning above:\n    " + ", ".join(dict.fromkeys(_warns)))
    else:
        print("Everything on the list is installed and works.")

    if args.no_doctor:
        return

    runner = str(python.with_name("pythonw.exe")
                 if WIN and python.with_name("pythonw.exe").exists()
                 else python)

    print("\nStart it with:")
    for key in ("lyrics", "editor"):
        if key in apps:
            print(f"    {runner} {ROOT / APPS[key][1]}")

    print("\nThe rest of the setup -- players, the Spotify debug port, caches,\n"
          "and the desktop shortcuts -- is doctor.py:")
    print(f"    {python} {ROOT / 'mild-lyrics' / 'doctor.py'}")
    if ask.ask("Run it now?", default=True):
        print()

        which = "both" if len(apps) == 2 else next(iter(apps))

        spawn([str(python), str(ROOT / "mild-lyrics" / "doctor.py"),
               "--for", which])


def main() -> int:
    """Check, install and report, in that order; or the one job a flag names."""
    args = _arguments()

    done = _asked_by_the_app(args)

    if done is not None:
        return done

    ask = Asker(args.check, args.yes, args.heavy)

    if args.uninstall is not None:
        return uninstall(args, ask)

    cat = catalogue(pathlib.Path(args.last) if args.last else None)

    done = _lists(args, ask, cat)

    if done is not None:
        return done

    picks = None

    if args.pick is not None:
        picks = resolve_picks(args.pick, cat)
        # What was ticked is the answer: nothing below asks again.
        ask = Asker(args.check, True, True)

        if picks & {"app:lyrics", "app:editor"}:
            args.for_ = ("both" if {"app:lyrics", "app:editor"} <= picks
                         else "lyrics" if "app:lyrics" in picks else "editor")

        save_picks(picks)

    apps = choose_apps(args, ask)

    print("Mild Lyrics setup  --  "
          + ("Windows" if WIN else "macOS" if MAC else platform.system())
          + f" {platform.machine()}")
    print(f"{ROOT}\n")

    v = sys.version_info

    if v < MIN_PY:
        say(BAD, "Python", platform.python_version(),
            f"This needs {MIN_PY[0]}.{MIN_PY[1]} or newer. Nothing below can\n"
            "be checked against this one.")
        print(f"\n1 thing needs attention: Python {MIN_PY[0]}.{MIN_PY[1]}+")
        return 1

    say(OK, "Python", f"{platform.python_version()} at {sys.executable}")

    python = choose_python(args, ask)

    if python is None:
        return 1

    have_pip = pip_ready(python, ask)

    m = machine()

    say(OK, "This machine",
        f"{m['cores']} cores, {m['ram']:.1f} GB memory, "
        f"{m['free']:.1f} GB free here")

    extra: list[str] = []
    target_only = False

    if have_pip:
        plan = install_plan(python, args, ask)

        if plan is None:
            have_pip, target_only = False, True
        else:
            python, extra = plan

    print()
    for group in GROUPS:
        if wanted(group) and (group.app == "both" or group.app in apps):
            _set_up(group, python, args, ask, picks, extra, have_pip, target_only)

    print()
    check_programs(python, extra, have_pip, ask, apps, picks)

    print()
    if picks is None or "spotify:port" in picks:
        spicetify_port(ask)

    if picks is None or "spotify:shortcut" in picks:
        spotify_shortcut(ask)

    if "lyrics" in apps and (picks is None or "spotify:open" in picks):
        open_spotify_setting(ask)

    qt = probe(python, GROUPS[0].deps)

    if all(row.get("ok") for row in qt.values()):
        check_qt_opens(python)

    print()
    _last_words(python, apps, args, ask)

    return 1 if _fails else 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("\nstopped.")
        raise SystemExit(1)
