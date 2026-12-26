"""Paces, patience and limits: how often things are asked, and how long they are waited for."""

from __future__ import annotations

import math
import os
import sys

from drawing import frame_clock as FCK

mono = FCK.mono     # the one clock for elapsed time; see frame_clock.mono

MPRIS = "org.mpris.MediaPlayer2.Player"

# --- reading the player ---------------------------------------------------
SAMPLE_MS = 16                      # the pump's readings, a frame apart
POLL_MS, POLL_MS_EDGE = 250, 60     # the window's look at them; EDGE: near a song's end, or no lyrics yet
STALE_HOLD = 2.0                    # a playing clock that repeats itself is carried on for this long
READ_MOVED = 0.05                   # paused, a reading this far from the last is news for the window
SETTLE = 7.0                        # a song without lyrics counts as instrumental this long after it came

# --- the clock (clock.py) -------------------------------------------------
SLEW_MAX, SLEW_TIME = 0.6, 0.35     # a reading out by up to this is slid to over this long; further is a jump
SEEK_JUMP = 2.0                     # moved further than this over a pause: sought, not resumed
SEEK_GRACE, SEEK_FAR = 1.5, 1.0     # after a hand seek: readings this far from it, this soon, are the old place
RESYNC_NUDGE = 0.25                 # a resync seeks this far back
PIN_EDGE = 1.0                      # no pin this near a song's start or end
LINE_EARLY = 1e-6                   # a line jump lands this far before its start: AMLL fills a word from pos > start

UNPAUSE_DELAY = 0.25
RESUME_SETTLE = 1.0                 # after an unpause, readings are not slid to for this long
RESUME_MEASURE = 2.0                # ...and the hold it left is still being measured for this long

# Spotify over the port: a paused reading this near where the words stopped is its pause
# bookkeeping, not a move (measured -0.21..+0.13s); see the 2026-12-03 note.
STOP_NEAR = 0.5

# Spotify over the bus; see the 2026-12-15 note.
LEAP, LEAP_LEAST = 0.4, 0.015       # its position jumps on by this much, no sound with it (Clock._count)
LANDS, EVEN = 1.0, 5                # seconds that its standing still is its sound not begun (MprisTransport._stands)
REST_MOVED = 0.02                   # its position stands still while paused: more is a move

# How long after the restart Spotify's engine stamps the sound really starts again (Linux:
# 32-41ms over 7 unpauses, 2026-12-03); unmeasured elsewhere.
RESUME_START = 0.035 if sys.platform.startswith("linux") else 0.0

# Windows' debug port freezes the engine clock at the pause command while the sound plays
# on for ~0.26 s and restarts from where it stopped (loopback, 2026-12-16). The jump its
# clock makes at play is the sound's own move, not a lead over it: holding the words back
# for it puts them ~0.25 s behind the sound after every unpause.
PORT_PAUSE_FREEZES = sys.platform.startswith("win")
RESUME_STEP_FLOOR = 0.06


def _step_floor(got: dict) -> float:
    """How large a step must be on this player to mean anything: RESUME_STEP_FLOOR, or the
    player's own answer resolution ("grain") where the transport knows it. None, not learnt
    yet, says nothing of any step."""
    grain = got.get("grain", 0.0)

    if grain is None:
        return math.inf

    return max(RESUME_STEP_FLOOR, abs(float(grain)))


def _within(want: float, cap: float) -> float:
    """`want`, held inside +/-|cap|. The ceiling on a resume correction is a
    SIZE, and the correction has a direction of its own."""
    cap = abs(cap)

    return max(-cap, min(cap, want))


def _measured_cap(setting: float) -> float:
    """How large a MEASURED resume correction may be: `unpause_delay` where it is a
    ceiling, the default where it is not (its negative half is _stated_push's)."""
    return setting if setting > 0 else UNPAUSE_DELAY


def _stated_push(setting: float) -> float:
    """How far to move the words on top of what was measured: the negative half
    of `unpause_delay`, which no honest reading can reveal."""
    return setting if setting < 0 else 0.0


# --- frames ---------------------------------------------------------------
FPS_CAP_DEFAULT = 60.0
IDLE_STRETCH_AFTER = 1.0            # nothing moved for this long: FRAME_STRETCH_HZ
FRAME_STRETCH_HZ = 20.0
FRAME_IDLE_HZ = 10.0                # the window not showing
FRAME_TRAY_HZ = 2.0                 # hidden in the tray: drift, autosave and quit checks only
IDLE_PAINT_HZ = 4.0
PAGE_UNDER_HZ = 30.0                # Home behind the open settings, a song playing
VSYNC_WAIT_MS = 50                  # a frame callback this late is not waited for

# Drawing ahead is given up as not paced here when this many swaps in a row
# came at more than the screen's rate, by this margin -- see
# LyricsView._ahead_frame.
AHEAD_GIVE_UP = 60
AHEAD_PACED = 0.85

# Windows' Draw ahead (LyricsView._held_put) hands each frame over so that its
# swap comes back halfway through the refresh it is for. DWM takes what is
# there at the blank itself (its compose time is the blank's, read
# 2026-12-10), so a frame up just after one lands on either side of it from
# frame to frame. Qt's compose and swap after the hand-over took 2-6ms here,
# so that time is measured, the median over this many frames, and taken off.
HELD_COSTS = 31

# A frame drawn ahead that costs more than a refresh is aimed a whole number of blanks on,
# the stride: the fewest that HELD_FITS of the last HELD_JUDGE frames came within, judged
# only at a stride of 1. Above 1, 1 is tried again every HELD_TRY_S (doubled up to
# HELD_TRY_MOST while the larger one is kept), after HELD_WARM_S for the clocks to come up.
# Off unless MILD_HELD_STRIDE=on: slower as measured. Why and what: the 2026-12-24 note.
HELD_STRIDE_ON = os.environ.get("MILD_HELD_STRIDE", "").lower() in ("on", "1", "yes")
HELD_STRIDE_MOST = 2
HELD_FITS = 0.75
HELD_JUDGE = 96
HELD_WARM_S = 0.6
HELD_TRY_S = 3.0
HELD_TRY_MOST = 30.0

# A slower refresh heard from the frames is believed only while a paint takes
# less than this share of the current period -- see LyricsView._listen.
HEARD_SLOW_COST = 0.6

# How long a kept picture of the settings drawer is shown before what it says
# is checked against the settings again -- see LyricsView._paint_drawer.
DRAWER_REFRESH = 0.25

# --- memory ---------------------------------------------------------------
MB_ = 1 << 20                       # memory rows in follow.log, in MB

# The heap collected and frozen where no frame moves -- see LyricsView.gc_chore.
GC_CHECK_MS = 15_000
GC_FIRST_AFTER = 10.0               # seconds after start: the boot's objects are made by then
GC_EVERY = 300.0
GC_IDLE_FOR = 1.0                   # frames still this long
GC_FORCE_AFTER = 600.0
GC_FIRST_FORCE = 30.0               # started mid-song: the first freeze waits no longer

# --- fetching lyrics ------------------------------------------------------
POLL_IDLE = 0.4                     # the fetcher's look round with nothing to do
RETRY_FIRST = 0.3                   # doubled at each try, up to RETRY_MAX
RETRY_MAX = 30.0
WARM_LOOK = 0.25                    # songs fetched ahead: how often to see if the way is clear
WARM_PATIENCE = 60.0                # ...and for how long
PICK_KEPT = 1800.0                  # a pick made ahead stands this long (Fetcher._kept_pick)
SPICY_AGAIN_SLACK = 1.0             # seconds past the end of Spicy's limit before a song is asked again
TROUBLE_QUIET = 3600.0              # a source's trouble is said once in this long
GENIUS_TYPED_MS = 150               # typing stopped this long: Genius is searched

# --- the TTML Editor beside it --------------------------------------------
SAY_DRIFT = 0.25                    # the editor is told where the song is when it is out by this...
SAY_EVERY = 0.5                     # ...and at least this often

# How close Spotify must be to the editor's file to be left alone (its position
# agrees to ~50ms); FOLLOW_DRIFT still marks a new place.
FOLLOW_CLOSE = 0.15
FOLLOW_DRIFT = 0.35
FOLLOW_STEADY = 0.6                 # between two play or pause commands
FOLLOW_GONE = 2.0                   # no word from the editor for this long: it has gone
FOLLOW_AGAIN = 0.2                  # between two seeks
FOLLOW_TRIES = 4                    # seeks that moved nothing before it is given up...
FOLLOW_REST = 3.0                   # ...for this long

# How near the end of Spotify's own track the walk stops. Past its end is the
# NEXT track: a file a few seconds longer than Spotify's cut, seeked into its
# last stretch, skipped Spotify on, the new track threw the editor's document
# away, and every seek after that skipped again. Generous, for crossfade.
FOLLOW_END = 3.0
# Mild Lyrics' own player begins the next song before this one's end: the longest overlap and the
# silence it leaves out (smart_fade's MOST and TRIM_MOST), and as much again as above.
FOLLOW_END_OWN = 25.0

# Spotify left paused while the editor plays at another speed is put right
# only this far out (or when the editor stops). Kept within FOLLOW_CLOSE it
# was seeked every FOLLOW_AGAIN -- four times a second at 0.69x, on the
# window's own thread.
FOLLOW_PARK = 3.0
