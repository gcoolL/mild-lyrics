"""
The lyrics document every provider is turned into: what one looks like, what it
says, and what this program makes of it -- the timeline the window draws from,
the syllabifier, the romanisations and furigana, and the renderers for text,
LRC, Enhanced LRC and TTML. The commands below are a front door onto it and
onto lyric_sources.

The shape is the Spicy Lyrics API's, which is why this module was called
spicy_lyrics.py until 2026-12-12: it began as a reader for the Spicetify
extension's cache inside the running Spotify app. Fetching -- from Spicy
Lyrics and every other source -- is lyric_sources' job now (see
LS.from_spicy), and asking Spotify what is playing is spotify_dom's
(current_track_id, player_state).

The document:

    { Type: "Syllable"|"Line"|"Static", id, source, SongWriters[],
      StartTime, EndTime, TTMLUploadMetadata?, Content: [ line, ... ] }

    Syllable line: { Type, OppositeAligned, Lead: { Syllables: [
                       {Text, IsPartOfWord, StartTime, EndTime} ],
                     StartTime, EndTime }, Background: [ group, ... ] }
    Line line:     { Type, OppositeAligned, Text, StartTime, EndTime }
    Static line:   { Text }                    -- filed under `Lines`, not `Content`

    All times are SECONDS (floats). `source` is spl (the community), aml
    (Apple Music) or spt (Spotify), named the short way at the one door
    documents come in by; see LS._spicy_docked, which also files the credits
    under TTMLUploadMetadata and takes out the zero-width spaces.

ATTRIBUTION is a condition of the API, not a courtesy. Wherever the lyrics
are, the provider is named, and where the sync is the community's, the
uploader and the maker are named and LINKED -- each contributor carries the
`url` of their own page, and that is the link a credit line points at. Those
two are absent, not empty, on a catalogue's answer, so nothing may draw a
blank credit line; a document that names no source at all is credited to
nobody rather than to somebody. The window does this in
lyrics_gui.LyricsView.credit_rows.

Formats:
    text  plain lines, no timing
    lrc   standard LRC, one [mm:ss.xx] tag per line. Line-level ONLY -- the
          format cannot express word timing, so Syllable data is collapsed.
    elrc  Enhanced LRC (A2): [mm:ss.xx]<mm:ss.xx>syl<mm:ss.xx>syl...
          Preserves per-syllable timing. Degrades to line-level for Line/Static
          entries, which carry no syllable data. Use this for karaoke sync.
    json  the document as it is held, less the zero-width spaces Spicy Lyrics
          writes into it; nothing else discarded

Usage:
    python3 mild-lyrics/lyric_doc keys                        # track ids fetched so far
    python3 mild-lyrics/lyric_doc watch                       # karaoke; overlapping lines and
                                                  #   backing vocals both shown
    python3 mild-lyrics/lyric_doc watch --offset -0.3         # show lines 300ms earlier
    python3 mild-lyrics/lyric_doc watch --split long          # also break up held words
    python3 mild-lyrics/lyric_doc watch --no-karaoke          # plain line-at-a-time

`get` and `dump` refuse: Spicy Lyrics' terms let its syncs be shown, never
downloaded. The player's save (S) writes Apple Music's sync instead. `watch`
shows them in a terminal only, and refuses a pipe or a redirect.

None of that needs a key: Spicy Lyrics is asked through its relay (see
LS._spicy_relayed), which spends a few seconds on a proof of work about once
an hour. Asking what is
playing, and following it, still wants Spotify started with a DevTools port --
or, on Linux, nothing at all, since the session bus answers the same question:

    pkill -x spotify                                       # Linux
    spotify --remote-debugging-port=9222 >/dev/null 2>&1 &

    osascript -e 'quit app "Spotify"'                      # macOS
    open -a Spotify --args --remote-debugging-port=9222

    "%APPDATA%\\Spotify\\Spotify.exe" --remote-debugging-port=9222   # Windows
"""

from __future__ import annotations

import argparse
import os
import pathlib
import sys
import time

from .lines import active_indices, karaoke, timeline
from .writing import render


def _player(a):
    """A connection to the running Spotify, or None; only the two now-playing
    commands need one."""
    try:
        from media_controls.spotify_dom import connect

        return connect(a.port, a.target)
    except SystemExit:
        return None
    except Exception:                                    # noqa: BLE001
        return None


def _sources():
    """lyric_sources, imported only when a command needs it (it imports this
    module)."""
    import lyric_sources

    return lyric_sources


def main() -> None:
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )

    p.add_argument("--port", type=int, default=9222)
    p.add_argument("--target")

    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("keys", help="track ids fetched to this machine so far")

    g = sub.add_parser("get", help="(refused: Spicy Lyrics syncs are not handed out)")

    g.add_argument("track", nargs="?", help="track id (default: currently playing)")
    g.add_argument("--format", choices=["text", "lrc", "elrc", "ttml", "json"], default="text")
    g.add_argument("--background", action="store_true", help="include backing vocals")
    g.add_argument("--refresh", action="store_true",
                   help="ask the API again even if this track is already held")
    g.add_argument("-o", "--out", help="write to file instead of stdout")

    d = sub.add_parser("dump", help="(refused: Spicy Lyrics syncs are not handed out)")

    d.add_argument("outdir")
    d.add_argument("--format", choices=["text", "lrc", "elrc", "ttml", "json"], default="elrc")
    d.add_argument("--background", action="store_true")
    d.add_argument("--batch", type=int, default=100, help="entries read per page")

    w = sub.add_parser("watch", help="follow lyrics live against playback position "
                                     "(to a terminal only: Spicy Lyrics' terms let its syncs "
                                     "be shown, not piped or saved)")

    w.add_argument("--interval", type=float, default=0.15)
    w.add_argument("--karaoke", action=argparse.BooleanOptionalAction, default=True,
                   help="highlight syllables as they are sung (default: on)")
    w.add_argument("--split", choices=["none", "long", "all"], default="none",
                   help="none (default): use the sync's own syllable splits only. "
                        "long: also subdivide words held past --split-threshold, "
                        "where a frozen highlight is most visible. all: subdivide "
                        "every word. long/all INTERPOLATE timings -- estimates, not "
                        "measurements; real IsPartOfWord splits are never touched.")
    w.add_argument("--split-threshold", type=float, default=0.7, metavar="SECS",
                   help="with --split long, the held-word cutoff (default 0.7s)")
    w.add_argument("--offset", type=float, default=0.0, metavar="SECS",
                   help="shift lyrics in time: positive = later, negative = earlier "
                        "(e.g. --offset -0.3 to show lines 300ms sooner)")
    w.add_argument("--no-colour", "--no-color", dest="no_colour", action="store_true")

    a = p.parse_args()
    LS = _sources()

    from media_controls import spotify_dom as SD

    cdp = None
    said: set = set()

    try:
        if a.cmd == "keys":
            for k_id in LS.spicy_ids():
                print(k_id)

        elif a.cmd == "get":
            cdp = None if a.track else _player(a)
            track = a.track or SD.current_track_id(cdp)

            if not track:
                sys.exit("No track id given and the player would not say. "
                         "Pass one: lyric_doc.py get <trackid>")

            try:
                body = LS.spicy_lyrics(track, refresh=a.refresh)
            except LS.SpicyError as exc:
                sys.exit(f"{track}: {exc}")

            if not body:
                sys.exit(f"Spicy Lyrics has no lyrics for {track}.")

            if LS.spicy_made(body):
                sys.exit(f"{track}: a Spicy Lyrics sync, which is not handed "
                         f"out. The player's save (S) writes Apple Music's "
                         f"instead.")

            try:
                text = render(body, a.format, a.background)
            except ValueError as exc:
                sys.exit(f"{track}: {exc}")

            if a.out:
                pathlib.Path(a.out).write_text(text + "\n", encoding="utf-8")
                print(f"wrote {len(text.splitlines())} lines to {a.out}", file=sys.stderr)
            else:
                print(text)

        elif a.cmd == "dump":
            # Everything held here came from the Spicy Lyrics API, whose
            # terms let it be shown, never downloaded.
            sys.exit("Spicy Lyrics syncs are not handed out as files. The "
                     "player's save (S) writes Apple Music's instead.")

        elif a.cmd == "watch":
            if not sys.stdout.isatty():
                # Every line here is the Spicy Lyrics API's, and a pipe or a
                # redirect is a copy of them (Terms 5: no export of any kind).
                sys.exit("watch shows Spicy Lyrics syncs in a terminal only; it "
                         "will not write them to a pipe or a file.")

            cdp = _player(a)
            colour = sys.stdout.isatty() and not a.no_colour and not os.environ.get("NO_COLOR")
            track, lines, unsynced = None, [], False
            region, printed, started, retry_at = [], set(), False, 0.0

            def load(tid):
                """This track's lines, or [] -- and why, once, where it was
                the API that would not say rather than the song that has no
                lyrics."""
                try:
                    body = LS.spicy_lyrics(tid)
                except LS.SpicyError as exc:
                    if str(exc) not in said:
                        said.add(str(exc))
                        print(f"--- {exc}", file=sys.stderr, flush=True)

                    return []

                if not body:
                    return []

                return timeline(body, split=a.split, threshold=a.split_threshold)

            while True:
                tid, pos, status = SD.player_state(cdp)

                pos -= a.offset

                if tid != track:
                    track, unsynced, lines = tid, False, []
                    region, printed = [], set()

                    if tid:
                        lines = load(tid)
                        head = f"--- {tid} "

                        if not lines:
                            head += "(nothing for this track)"

                            retry_at = time.monotonic() + 30.0
                        elif all(ln["start"] is None for ln in lines):
                            head += f"({len(lines)} lines, unsynced)"

                            unsynced = True
                        else:
                            n = sum(len(ln["syls"]) for ln in lines)

                            head += f"({len(lines)} lines" + (f", {n} syllables)" if n else ")")

                        print(head, file=sys.stderr, flush=True)
                        if unsynced:
                            for ln in lines:
                                print(ln["text"], flush=True)

                if not lines and track and time.monotonic() >= retry_at:
                    retry_at = time.monotonic() + 30.0
                    lines = load(track)

                    if lines:
                        unsynced = all(ln["start"] is None for ln in lines)
                        n = sum(len(ln["syls"]) for ln in lines)

                        print(
                            f"--- {track} ({len(lines)} lines"
                            + (", unsynced)" if unsynced else f", {n} syllables)"),
                            file=sys.stderr, flush=True,
                        )
                        if unsynced:
                            for ln in lines:
                                print(ln["text"], flush=True)

                if not lines or unsynced or status != "Playing":
                    time.sleep(max(a.interval, 0.3))
                    continue

                cur = active_indices(lines, pos)

                if not cur:
                    time.sleep(a.interval)
                    continue

                def decorate(ln, body):
                    pre = "    " if ln["background"] else ("  " if ln["opposite"] else "")

                    if ln["background"]:
                        body = f"({body})"

                        if colour:
                            body = f"\033[35m{body}\033[0m" if not a.karaoke else body

                    return pre + body

                if a.karaoke and colour:
                    while region and region[0] not in cur:
                        region.pop(0)

                    for i in cur:
                        if i not in region:
                            if started or region:
                                sys.stdout.write("\n")

                            region.append(i)

                            started = True

                    if region:
                        buf = ""

                        if len(region) > 1:
                            buf += f"\033[{len(region) - 1}A"

                        for k_at, i in enumerate(region):
                            ln = lines[i]

                            buf += "\r\033[K" + decorate(ln, karaoke(ln, pos, colour))
                            if k_at < len(region) - 1:
                                buf += "\n"

                        sys.stdout.write(buf)
                        sys.stdout.flush()
                else:
                    for i in cur:
                        if i not in printed:
                            printed.add(i)
                            print(decorate(lines[i], lines[i]["text"]), flush=True)

                    if len(printed) > 512:
                        printed = {i for i in printed if i in cur}

                time.sleep(a.interval)
    except KeyboardInterrupt:
        pass
    finally:
        if cdp is not None:
            cdp.close()
