"""The uploads that would not play, remembered for a while."""

from __future__ import annotations

import json
import pathlib
import time

from .common import keep_json

BLOCKED = [0.0]            # until when YouTube is not asked (it answered "confirm you're not a bot")


def _block_file() -> pathlib.Path:
    import lyric_sources as LS

    return LS.cache_root() / "youtube-blocked.json"


V4_ONLY = [0.0]            # until when YouTube is asked over IPv4 only (it flagged the IPv6 address)


def _blocked(e: Exception, v4: bool = False) -> bool:
    """Take a refusal in. True when it is worth asking once more, now over IPv4: YouTube flags
    addresses one at a time, and on 2026-10-22 it flagged an IPv6 address while IPv4 still answered."""
    if "not a bot" not in str(e):
        return False

    again = not v4                          # `v4`: that ask went out over IPv4 (asks run at once)

    if again:
        V4_ONLY[0] = max(V4_ONLY[0], time.time() + 1800.0)
    else:
        BLOCKED[0] = time.time() + 1800.0

    try:                        # kept across restarts: each start used to ask again (2026-10-22)
        keep_json(_block_file(), {"until": BLOCKED[0], "v4_until": V4_ONLY[0]})
    except Exception:                                    # noqa: BLE001
        pass

    return again


def _load_block() -> None:
    """The last run's waits taken up again; one further off than they ever are is not believed."""
    try:
        got = json.loads(_block_file().read_text())
    except Exception:                                    # noqa: BLE001
        return

    for box, key in ((BLOCKED, "until"), (V4_ONLY, "v4_until")):
        try:
            until = float(got.get(key) or 0.0)
        except (TypeError, ValueError):
            continue

        if time.time() < until < time.time() + 1800.0:
            box[0] = until


_load_block()
