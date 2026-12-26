"""Whose servers a cover sent by somebody else may be loaded from: none where the sender could see who asks.
Notes: docs/notes/mild-lyrics/online/listen_along.md, 2026-12-25."""

from __future__ import annotations

import urllib.parse

# These and what is under them belong to one service whole.
SERVICES = ("scdn.co", "spotifycdn.com", "mzstatic.com", "dzcdn.net", "ytimg.com", "sndcdn.com", "bcbits.com",
            "coverartarchive.org", "music.126.net")
# Only these names: beside them the same domain has servers anybody can rent (*.bc.googleusercontent.com).
NAMES = ("yt3.googleusercontent.com", "lh3.googleusercontent.com", "yt3.ggpht.com", "resources.tidal.com",
         "static.qobuz.com", "images.genius.com", "images.rapgenius.com", "y.gtimg.cn", "m.media-amazon.com")


def known(url) -> bool:
    """Whether this is a cover on a music service's own server, over https."""
    try:
        at = urllib.parse.urlsplit(url)
        host, port = (at.hostname or "").lower(), at.port
    except (AttributeError, TypeError, ValueError):
        return False

    # "\" and a name before "@" are read as the host by some and not by others.
    if at.scheme != "https" or port not in (None, 443) or "@" in at.netloc or "\\" in url:
        return False

    return host in NAMES or any(host == s or host.endswith("." + s) for s in SERVICES)
