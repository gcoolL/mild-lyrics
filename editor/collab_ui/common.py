"""Pace and tolerances, and small words the rest share."""

from __future__ import annotations

import sys
import traceback

# Following somebody's song: their playhead is shared when it jumps, starts,
# stops or changes speed, and every PLAY_EVERY seconds besides; a follower
# carries it forward and steps in only past FOLLOW_TOL.
PLAY_EVERY = 5.0
PLAY_JUMP = 0.5
FOLLOW_TOL = {"local": 0.4}       # Spotify's position lags its seeks: 1s
FOLLOW_TOL_ELSE = 1.0
HAND_TOL = 1.5                    # our own song moved this far by itself: a hand
STEER_GRACE = 1.5                 # after we seek or toggle, wait to see it take

DOC_MSGS_HOST = {"ops", "resync"}
DOC_MSGS_MEMBER = {"welcome", "state", "applied", "fix"}

# How long a change that moves lines about may wait for a hand to let go.
# Never longer: a gesture flag that is never cleared -- a press whose release
# went to a menu -- must not freeze everybody else's work on this screen.
HOLD_FOR = 0.8

# How long a session may take to move to a new host before it is finished
# anyway -- whoever has not come across by then is told to ask for an invite.
HANDOVER_WAIT = 60.0
TICK_EVERY = 5.0                  # the host looks for cursors standing still
ASKS_EACH = 5                     # unanswered asks kept from one person


class _Quiet:
    """Where an endpoint's chatter goes when no Multiplayer panel is open."""

    def say(self, *_a) -> None:
        pass

    show_nat = show_code = failed = say


def _unwire(net) -> None:
    """Take every handler off an endpoint's signals: it is being retired, and
    must not be heard saying `left` as it closes."""
    for sig in (net.status, net.nat, net.code, net.joined, net.connected,
                net.message, net.left, net.failed, net.voice):
        try:
            sig.disconnect()
        except TypeError:
            pass


def _retire(net) -> None:
    """Close an endpoint and let it go. It is a child of the Controller, so
    closed alone it would be kept until the editor closes."""
    _unwire(net)
    net.close()
    net.deleteLater()


def log(text: str) -> None:
    """One line to the terminal, for the next time a session misbehaves."""
    print(f"[multiplayer] {text}", file=sys.stderr, flush=True)


def _lines(n: int) -> str:
    return "one line" if n == 1 else f"{n} lines"


def _and(names: list) -> str:
    return names[0] if len(names) == 1 else \
        f"{', '.join(names[:-1])} and {names[-1]}" if names else ""


def _moves_lines(msg) -> bool:
    if msg.get("t") in ("welcome", "state"):
        return True

    ops_ = msg.get("ops")

    return isinstance(ops_, list) and any(
        isinstance(o, dict) and o.get("o") in ("del", "order") for o in ops_)


def _guarded(fn):
    """A slot the network calls. A slot that raises takes the whole editor
    down with it (and the lyric being worked on); a bug in multiplayer must
    cost the session, never the work."""

    def run(self, *args):
        try:
            return fn(self, *args)
        except Exception:                        # noqa: BLE001
            traceback.print_exc()
            try:
                self._end("left the session — something went wrong in "
                          "multiplayer (details in the terminal)")
            except Exception:                    # noqa: BLE001
                traceback.print_exc()

    run.__name__ = fn.__name__

    return run
