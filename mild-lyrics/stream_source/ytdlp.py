"""Audio links through yt-dlp, and streams saved to disk."""

from __future__ import annotations

import base64
import json
import pathlib
import re
import threading
import time

from online import yt_captions as YC
from .web import norm


def _ytdl(opts: dict):
    """A YoutubeDL with our own settings under `opts`; raises ImportError where yt-dlp is not installed."""
    import yt_dlp
    import music_video as MV

    base = {"quiet": True, "no_warnings": True, "skip_download": True, "noplaylist": True}

    try:
        from online import ytdlp_fresh

        base["js_runtimes"] = ytdlp_fresh.js_runtimes()      # not deno alone (yt-dlp's default)
    except Exception:                                        # noqa: BLE001
        pass

    if time.time() < MV.V4_ONLY[0]:
        base["source_address"] = "0.0.0.0"              # IPv4: YouTube flagged the IPv6 address

    return yt_dlp.YoutubeDL({**base, **opts})


AUDIO_FMT = "bestaudio[ext=m4a]/bestaudio[protocol^=http]/bestaudio"
# A download's: the best there is, whichever container (the player asks for M4A first)
BEST_FMT = "bestaudio[protocol^=http]/bestaudio"

# no HLS/DASH manifests: audio plays from the https file, and the m3u8 alone took ~1.1s a lookup
AUDIO_OPTS = {"format": AUDIO_FMT, "extractor_args": {"youtube": {"skip": ["hls", "dash"]}}}

# Asked first: visionos alone, which needs no player script. Its links are served at once, where a
# fresh c=TVHTML5 link (yt-dlp's default puts tv_samsung first) answers 403 for 4.3-12.7s
# (stream_relay.YOUNG). On 27 videos (2026-12-11) it gave the same itag 140, length, size and caption
# links as the default, in 0.83s against 2.58s (medians). The default is asked when it finds nothing.
AUDIO_FIRST = {"format": AUDIO_FMT,
               "extractor_args": {"youtube": {"skip": ["hls", "dash"], "player_client": ["visionos"]}}}
_AUDIO_YDL = threading.local()


def _audio_ytdl(first: bool = False):
    """This thread's kept YoutubeDL for audio lookups (`first`: AUDIO_FIRST's): its extractor keeps
    YouTube's player script, which a new one downloads again each lookup (0.5-1.1s, measured 2026-11-03)."""
    import music_video as MV

    v4 = time.time() < MV.V4_ONLY[0]
    pair = getattr(_AUDIO_YDL, "y", None)

    if pair is None:
        pair = _AUDIO_YDL.y = {}

    kept = pair.get(first)

    if kept is None or kept[0] != v4:
        if kept is not None:
            try:
                kept[1].close()
            except Exception:                            # noqa: BLE001
                pass

        kept = pair[first] = (v4, _ytdl(AUDIO_FIRST if first else AUDIO_OPTS))

    return kept[1]


def _drop_first() -> None:
    """This thread's kept AUDIO_FIRST session let go: the next lookup starts a new one."""
    kept = (getattr(_AUDIO_YDL, "y", None) or {}).pop(True, None)

    if kept is not None:
        try:
            kept[1].close()
        except Exception:                                # noqa: BLE001
            pass


def _audio_info(url: str) -> dict:
    """yt-dlp's info for `url`: AUDIO_FIRST's for a YouTube link (asked for once more in a new session when
    the link is refused past its first 1 MB), else the default clients'. A bot check is raised as it is:
    they would be refused alike, and _audio takes it to MV._blocked."""
    if "youtube.com/" in url or "youtu.be/" in url:
        from online import stream_relay as SR

        try:
            why = "no link"

            for _ in range(2):
                info = _audio_ytdl(True).extract_info(url, download=False)

                if not info.get("url"):
                    break

                if not SR.refused_past(info["url"]):
                    return info

                why = "refused past 1 MB"

                SR._note("audio-first-refused", url=url[:120])
                _drop_first()
        except ImportError:
            raise
        except Exception as e:                           # noqa: BLE001
            if "not a bot" in str(e):
                raise

            why = str(e)[:160]

        SR._note("audio-first-missed", url=url[:120], why=why)     # the local player's follow.log

    return _audio_ytdl().extract_info(url, download=False)


def recase(theirs: str, ours: str) -> str:
    """Apple's words in the song's own casing: Apple title-cases everything ("Ugly"), where
    the artist's release, Deezer and YouTube Music all write "ugly"."""
    if not ours or not theirs:
        return theirs or ours

    squash = lambda s: re.sub(r"[\W_]+", "", s.casefold())

    if squash(theirs) == squash(ours):
        return ours                     # only case and punctuation differ ("Isn't It Obvious"): the release's

    own = {squash(w): w for w in re.findall(r"\w[\w'’]*", ours)}

    return re.sub(r"\w[\w'’]*", lambda m: own.get(squash(m.group(0)), m.group(0)), theirs)


_FEAT = re.compile(r"\s*[\(\[]\s*(?:feat|ft|featuring|with)\.?\s+([^\)\]]+)[\)\]]"
                   r"|\s+(?:feat|ft|featuring)\.?\s+(.+)$", re.I)


def drop_credited_feat(title: str, artist: str) -> str:
    """"Psychoboost feat danny brown" by "Jane Remover, Danny Brown" -> "Psychoboost": a featured
    name the credits already carry is said once. Kept when any name in it is not credited."""
    credited = {norm(a) for a in re.split(r",|&", artist or "") if norm(a)}

    def cut(m):
        names = [norm(n) for n in re.split(r",|&|\band\b", m.group(1) or m.group(2)) if norm(n)]

        return "" if names and all(n in credited for n in names) else m.group(0)

    return _FEAT.sub(cut, title or "").strip() or title


class YouTubeBlocked(RuntimeError):
    """YouTube answered "confirm you're not a bot": every upload fails alike until it lifts."""


def yt_blocked() -> float:
    """Seconds until YouTube is asked again (0 when it may be); shared with music videos."""
    import music_video as MV

    return max(0.0, MV.BLOCKED[0] - time.time())


def _audio(video: str) -> tuple[str, float, float]:
    """(stream url, seconds long, unix time it stops working)."""
    url = video if video.startswith("http") else "https://music.youtube.com/watch?v=" + video

    if ".bandcamp.com/track/" in url:
        from online import pasted_links                  # yt-dlp no longer reads Bandcamp's pages (2026-10)

        return pasted_links.bandcamp_audio(url)

    import music_video as MV

    if yt_blocked() and "soundcloud.com/" not in url:
        raise YouTubeBlocked("YouTube asked to confirm we are not a bot")

    v4 = time.time() < MV.V4_ONLY[0]

    try:
        info = _audio_info(url)
    except ImportError:
        return _audio_cli(url)
    except Exception as e:                               # noqa: BLE001
        if not MV._blocked(e, v4):
            raise

        try:
            info = _audio_info(url)                      # once more, over IPv4 (see MV._blocked)
        except Exception as e2:                          # noqa: BLE001
            MV._blocked(e2, True)
            if yt_blocked():
                raise YouTubeBlocked("YouTube asked to confirm we are not a bot") from e2

            raise

    if info.get("id"):
        YC.LINKS[info["id"]] = YC.links_of(info)      # its captions, for the lyrics on its clock

    stream = info.get("url") or ""
    exp = re.search(r"[?&]expire=(\d+)", stream)

    return stream, float(info.get("duration") or 0), float(exp.group(1)) if exp else _policy_end(stream)


def _policy_end(url: str) -> float:
    """When a CloudFront-signed link (SoundCloud's HLS) stops opening: its Policy's
    DateLessThan, ~5 min after it was made, not its 2-hour expires=."""
    m = re.search(r"[?&]Policy=([^&]+)", url)

    try:
        p = m.group(1).replace("-", "+").replace("_", "=").replace("~", "/")
        st = json.loads(base64.b64decode(p + "=="))["Statement"][0]

        return float(st["Condition"]["DateLessThan"]["AWS:EpochTime"])
    except Exception:                                    # noqa: BLE001
        return time.time() + 3600


def save_stream(url: str, folder: pathlib.Path, name: str, on=None) -> str:
    """The stream Mild Lyrics is playing, saved whole into `folder` for the editor: the same
    recording as heard, and no YouTube lookup (the link is already signed). Its path.
    `on(got, want)`: called as it comes in; raising from it ends the save."""
    import urllib.parse

    mime = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query).get("mime", [""])[0]
    ext = {"audio/mp4": ".m4a", "audio/webm": ".webm", "audio/mpeg": ".mp3"}.get(mime, ".m4a")

    folder.mkdir(parents=True, exist_ok=True)

    path = folder / (re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name.strip(" -"))[:120] or "song")
    path = path.with_name(path.name + ext)
    tmp = path.with_name(path.name + ".part")

    # googlevideo paces a request with no Range to ~32KB/s (100s a song); "bytes=0-" comes at full speed.
    # open_new waits out a just-made link's 403, as the relay does for the player.
    from online import stream_relay as SR

    try:
        with SR.open_new(url, {"User-Agent": "Mozilla/5.0", "Range": "bytes=0-"}, timeout=20) as r, \
                open(tmp, "wb") as f:
            want = r.headers.get("Content-Length", "")

            while chunk := r.read(1 << 16):
                f.write(chunk)
                if on is not None:
                    on(f.tell(), int(want) if want.isdigit() else 0)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise

    got = tmp.stat().st_size

    if got < 32 * 1024:
        tmp.unlink(missing_ok=True)
        raise OSError("the stream came back nearly empty")

    # A connection dropped mid-body reads as a clean end (http.client returns b"", no error):
    # a throttled googlevideo kept 590KB of a 3.7MB song as the whole of it, and the kept copy
    # stopped at 48s on every play after (2026-12-04).
    if want.isdigit() and got < int(want):
        tmp.unlink(missing_ok=True)
        raise OSError(f"the stream ended early: {got} of {want} bytes")

    tmp.replace(path)
    return str(path)


def _audio_cli(url: str) -> tuple[str, float, float]:
    """_audio by the yt-dlp program, where Python has no yt_dlp of its own."""
    import noconsole
    import music_video as MV
    from music import local_align

    v4 = ["-4"] if time.time() < MV.V4_ONLY[0] else []
    out = noconsole.run(local_align.ytdlp() + v4 + [
        "-f", AUDIO_FMT, "--extractor-args", "youtube:skip=hls,dash", "--print", "url", "--print", "duration", "--", url],
        capture_output=True, text=True, timeout=60).stdout.split()

    if len(out) < 2:
        raise RuntimeError("yt-dlp found no audio")

    exp = re.search(r"[?&]expire=(\d+)", out[0])

    return out[0], float(out[1] or 0), float(exp.group(1)) if exp else time.time() + 3600
