"""The protocol's version, limits and names."""

from __future__ import annotations

import re

# 3 since the relay rooms (collab_ws) replaced the direct route: an editor
# from before them says "a different version" rather than failing quietly.
# (2 was never a protocol: it is what a locked invite was, before.)
# 4 since the relay has no keepalives: a 3 would time out a quiet session.
PROTO = 4

# Hard limits on what a peer may send. Generous for any real song -- the
# longest in the test corpus is 240 lines -- and small enough that a hostile
# message cannot make the editor do real work.
MAX_LINES = 3000
MAX_SYLS = 400
MAX_BG = 8
MAX_TEXT = 200
MAX_ROMAN = 400
MAX_TIME = 86400.0
MAX_META_KEYS = 32
MAX_META_STR = 300
MAX_META_LIST = 40
MAX_PARTS = 200
MAX_PART_LINES = 64
MAX_PART_WORDS = 64
MAX_OPS = 4 * MAX_LINES + 8
MAX_NAME = 32
MAX_PEERS = 8
STRIKES = 3
MAX_NOTE = 300
MAX_NOTES_LINE = 20
MAX_NOTES = 500
MAX_CONTRIBUTORS = 64      # names in SyncedBy, and handed to a new host
MAX_CHAT = 500             # one chat message, in characters
MAX_CHAT_KEPT = 200        # messages kept, and handed to whoever joins
CHAT_BURST = (8, 10.0)     # at most this many from one person in this many s
STATE_GAP = 1.0            # the whole lyric to one person: no oftener than this
MAX_OUTLINE = 480_008      # characters of a song's loudness outline (an hour)

# What this editor can do beyond PROTO 1, said in the hello and the welcome.
# Something an older editor does not know is a message it calls wrong, and
# it then leaves (a joiner) or drops the sender (a host): so a new kind of
# message goes only to an editor that said it knows it.
# "solo": Edit everything, and asking for and giving lines.
CAN = ("chat", "play", "voice", "solo")
PLAY_GAP = 0.15            # playheads from one person closer than this: dropped
ASK_GAP = 1.0              # asks from one person closer than this: dropped
SEL_HOLD = 8               # a selection over this many lines holds none of them
HOLD_IDLE = 120.0          # a cursor untouched this long lets its line go

UID = re.compile(r"[0-9a-f]{12}\Z")

# A hold on one word, in "hold single words" mode: line uid / voice / word.
WORD_KEY = re.compile(r"([0-9a-f]{12})/(\d{1,2})/(\d{1,4})\Z")
AGENT = re.compile(r"v\d{1,2}\Z")
META_KEY = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,31}\Z")

# Taken out of anything a peer names or says before it is shown. The status
# line and the toasts are QLabels, which take a string that looks like markup
# AS markup -- so a name cannot carry < > or &, and can never be a tag.
CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f\u200b-\u200f\u2028-\u202e\u2066-\u2069<>&]")

# For what people write -- notes and chat -- the same, but "&" stays: a link
# with a query string needs it ("watch?v=…&t=42" became "watch?v=…+t=42").
# < and > still go (to ‹ ›), and those are what make a label read markup.
SAID_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f\u200b-\u200f\u2028-\u202e\u2066-\u2069]")

COLOURS = ["#5ec8ff", "#ff8a5e", "#9be36c", "#e58cff", "#ffd45e",
           "#5effc8", "#ff5e9a", "#a0a8ff"]


class Bad(ValueError):
    """What a peer sent is not something this protocol would ever send."""
