"""The command line: every option, and what fills in the ones not given."""

from __future__ import annotations

import argparse

import music_video as MV
from drawing import gpu_canvas as GC, reduce_motion as CALM
from popups import debug_hud as DH, tray as TR
from sound import out_delay as OD
from system import memory_mode as MM
from words import periodic as PT
from .config import CONFIG, load_settings, OLD_VALUES, SAVE_HOME
from .defaults import (
    ALIGNMENTS, ART_SIDES, ART_VIZ_MODES, BACKDROPS, BG_MODES, DEFAULTS, FONT_WHERE, GLOW_TINTS,
    MESH_STYLES, NP_LAYOUTS, POWER_MODES, RENDER_MODES, REVIEW_AUTO, ROMAN_MODES, SCROLL_WHEN,
    SOURCE_LISTS, SRC_DEFAULT, TRANSPORT_PLACES, UNPAUSE_MODES, VBLANK_MODES, VIEW_MODES,
    VIZ_MODES,
)
from .tuning import UNPAUSE_DELAY

# What `--help` prints above the options.
ABOUT = """
Apple Music / Spicy Lyrics-style lyrics window for the running Spotify app.

Fetches lyrics from Spicy Lyrics' API (see lyric_sources.py) and renders them
against the MPRIS playback clock. Layout mirrors the Spicy Lyrics view in Spotify:
album art panel on the left, lyrics column on the right, every line the same
size with depth conveyed by opacity + distance blur rather than scaling, and
the active line filling syllable-by-syllable as it is sung.

That column is one of several -- see renderers/, and --renderer. The window
draws the background, the cover, the header and every overlay; what happens
between them belongs to whichever renderer is holding the column.

Requires Spotify started with a DevTools port:

    spotify --remote-debugging-port=9222 &

Run:
    mild-lyrics.pyw                 # windowed
    mild-lyrics.pyw --fullscreen
    mild-lyrics.pyw --offset -0.3   # start with a timing offset
    mild-lyrics.pyw --split long    # subdivide held words (interpolated)
    mild-lyrics.pyw --top --opacity 0.9   # desktop overlay
    mild-lyrics.pyw --no-resync     # don't nudge Spotify on auto-advance
    mild-lyrics.pyw --no-auto-time  # don't measure each song's own timing
    mild-lyrics.pyw --unpause-delay 0.3   # hold the words longer on unpause

Look:
    mild-lyrics.pyw --bg mesh --align centre --sung-colour auto
    mild-lyrics.pyw --focus 2 --bg-dim 0.85     # cinematic, one line at a time
    mild-lyrics.pyw --bg solid --bg-motion 0 --pop 0 --edge 0   # flat and still
    mild-lyrics.pyw --bg clear --bg-dim 0.35 --top   # see-through, over the desktop
    mild-lyrics.pyw --renderer spotlight        # one line, large, no scrolling
    mild-lyrics.pyw --renderer word             # one word at a time
    mild-lyrics.pyw --rise 2 --pop 0            # words go up as sung, and stay

Keys:
    M         settings menu -- everything below is editable there, so there is
              nothing to memorise; arrows or the scroll wheel change a value
    /         search every cached song by any line in it, and Genius for the
              lines no cached song has; Enter plays the hit
    I         what this song is: type, language, songwriters, analysis
    Y         review the document on screen -- the characters that should not
              be in a lyric, the syllable splits, and everything overlapping
              everything else; meant for a TTML you dropped in or are writing.
              K in there says a seam it doubted is right, and the splitter
              learns the word for good -- in here and in the editor both
    Shift+Y   mark those faults on the words while the song plays
    F / F11   fullscreen          Space     play/pause
    [ / ]     this track -/+ 50ms < / >     seek -/+ 5s
    Shift+[ ] the same, by 10ms
    0         clear this track    Shift+0   reset global offset
    Up / Down previous / next line
    N / P     next / prev track   X         resync to audio
    D         background style    L         line alignment
    V         visualiser
    E         word pop            O         focus mode
    U         sung colour         G / B     glow / depth blur
    A         regular/compact     + / -     text size
    C         copy line           Shift+C   copy all
    S         save as .ttml       Shift+S   copy a lyric card
    R         reload lyrics       Shift+R   fix this line's romaji
    Shift+G   fetch a human romanisation from Genius (needs a token, set in M)
    T         always on top       H / ?     this help
    Q / Esc   quit
    click a line to seek to it, drag the progress bar to scrub, scroll to
    browse (it re-centres after a moment), scroll on the volume bar to change
    it, double-click the art to go full.

Everything above persists to ~/.config/spicy-lyrics/gui.json between runs.
"""


def parser() -> argparse.ArgumentParser:
    """Every option. `--help` lists them in the order they are added, so the calls below keep it."""
    ap = argparse.ArgumentParser(
        description=ABOUT, formatter_class=argparse.RawDescriptionHelpFormatter
    )

    bg = ap.add_argument_group("background")
    fx = ap.add_argument_group("lyric effects")
    browse = ap.add_argument_group("browse view")
    src = ap.add_argument_group("lyric sources, in priority order")
    blends = ap.add_argument_group(
        "blends: Apple Music's lines with another source's word timing under "
        "them. Asked in the order you ranked the source lending the clock, "
        "and only where every source they draw on is switched on")
    bars = ap.add_argument_group(
        "status bars", "read the sung line from the running window; no window opens")

    _column(ap)
    _background(bg)
    _effects(fx)
    _trolls(fx)
    _browse_view(browse)
    _sources(src)
    _blends(blends)
    _review(ap)
    _around_the_words(ap)
    _picking_a_sync(src)
    _sung_colour(fx)
    _cover_and_player(ap)
    _other_colours(fx)
    _wall_and_layout(ap)
    _timing(ap)
    _window(ap)
    _battery(ap)
    _drawing(ap)
    _debugging(ap)
    _status_bars(bars)

    return ap


def _column(ap) -> None:
    """The words' split, light and scrolling."""
    ap.add_argument("--port", type=int, default=9222)
    ap.add_argument("--offset", type=float)
    ap.add_argument("--split", choices=["none", "long", "all"], default="none")
    ap.add_argument("--split-threshold", type=float, default=0.7)
    ap.add_argument("--merge-ms", type=float, metavar="MS",
                    help="draw a word whole when every one of its syllable "
                         "boundaries lands within this many MILLISECONDS of "
                         "where a plain letter-count would put them -- such a "
                         "split changes nothing on screen and costs a fragment. "
                         "Flat rather than a fraction of the word, because a "
                         "boundary is seen where it lands and not in percent of "
                         "the word it is inside. 0 shows every split the source "
                         "wrote (default 0)")
    ap.add_argument("--blur", type=float, metavar="SCALE",
                    help="depth-blur strength for distant lines (default 1.0)")
    ap.add_argument("--glow", type=float, metavar="SCALE",
                    help="bloom strength on sung text, 0 disables (default 1.0)")
    ap.add_argument("--word-glow", type=float, metavar="SCALE",
                    help="light every word of the column from behind, not only "
                         "the one being sung, 0 disables (default 0). Stacks "
                         "with --glow, which is the sung word's own halo. The "
                         "scrolling renderers only -- flow, snap and amll")
    ap.add_argument("--pop-glow", type=float, metavar="SCALE",
                    help="light only the long syllables -- the ones held past "
                         "--pop-min, which are the ones that pop -- while they "
                         "are sung, 0 disables (default 0)")
    ap.add_argument("--font-scale", type=float, metavar="SCALE",
                    help="multiplier on the lyric text size (default 1.0)")
    ap.add_argument("--interlude", type=float, metavar="SECS",
                    help="show dots for instrumental gaps at least this long, "
                         "0 disables (default 4.0)")
    ap.add_argument("--scroll-lead", type=float, metavar="SECS",
                    help="begin scrolling to the next line this long before it "
                         "starts, once the line before it has finished; "
                         "0 waits for the line itself (default 0.35)")
    ap.add_argument("--scroll-when", choices=SCROLL_WHEN,
                    help="when a line is still sung as the next begins, move on "
                         "at its end or at the next line's start (default line end)")
    ap.add_argument("--hide-gaps", action=argparse.BooleanOptionalAction, default=None,
                    help="give an instrumental gap's dots no room until the "
                         "gap starts, and none again once it ends, as Spicy "
                         "Lyrics does -- the scrolling renderers only (default off)")
    ap.add_argument("--resume-button", action=argparse.BooleanOptionalAction,
                    default=None,
                    help="after scrolling the lyrics by hand, hold them until "
                         "a Resume button is pressed, instead of catching up "
                         "after 4s (default off)")
    ap.add_argument("--focus-height", type=float, metavar="FRAC",
                    help="where the line being sung sits in a scrolling "
                         "renderer, as a fraction of the window's height from "
                         "the top, measured to the line's middle (default 0.40)")


def _background(bg) -> None:
    """The wall behind the words."""
    bg.add_argument("--bg", choices=BG_MODES,
                    help="art: blurred cover, slowly drifting (default). "
                         "kawarp: the cover tinted, blurred and warped like a "
                         "fluid, after Better Lyrics' Kawarp; needs numpy, and "
                         "is drawn as art without it. "
                         "mesh: animated blobs in the cover's palette, no cover "
                         "needed. solid: flat, nothing moving. clear: no wall at "
                         "all -- the window is see-through and the lyrics sit on "
                         "whatever is behind it, with --bg-dim as the only thing "
                         "between them. clear-framed: the same, "
                         "keeping the title bar and borders. Needs a compositor, which Wayland and "
                         "Windows always have and X11 usually does; see "
                         "--backdrop for what fills the glass.")
    bg.add_argument("--backdrop", choices=BACKDROPS,
                    help="what the desktop should put behind a clear window. On "
                         "Windows 11 22H2 and up these are DWM's own materials: "
                         "mica samples the wallpaper and barely moves, acrylic "
                         "blurs whatever is actually behind the window, tabbed "
                         "is mica a shade darker. auto and none ask for nothing "
                         "and leave plain glass (default), which is the only "
                         "one of these that has been tested -- the materials "
                         "are written blind and are worth trying rather than "
                         "relying on. On KDE any of the three asks KWin's Blur "
                         "effect to blur what is behind the window, where PyQt "
                         "runs on the system's Qt; elsewhere it does nothing.")
    bg.add_argument("--mesh-style", choices=MESH_STYLES,
                    help="how the mesh spends the album's colours. blobs: the "
                         "drifting circles (default). wash: the dominant colour "
                         "down the window from the top and the next one back up "
                         "from the bottom, which is the flat tinted page a "
                         "Genius album gets. veil: one tint over the whole "
                         "window, nothing moving in it.")
    bg.add_argument("--mesh-tint", type=float, metavar="SCALE",
                    help="how strongly the mesh colours read; past 1.0 the album "
                         "tint carries the window rather than sitting behind it "
                         "(default 1.0). Note --bg-dim veils whatever this "
                         "paints, so a bold wash usually wants that lower too.")
    bg.add_argument("--mesh-spread", type=float, metavar="SCALE",
                    help="how far each colour reaches: blob size in blobs, how "
                         "far down the window the gradient carries in wash, and "
                         "how much of the second colour is mixed into the first "
                         "in veil (default 1.0)")
    bg.add_argument("--mesh-colours", "--mesh-colors", dest="mesh_colours",
                    type=int, metavar="N",
                    help="how many of the cover's dominant colours the mesh may "
                         "use, 1 to 4; 1 is a single-colour background (default 4)")
    bg.add_argument("--kawarp-warp", type=float, metavar="0-1",
                    help="how far the kawarp background folds the cover; 0 is "
                         "the blurred cover standing still (default 1.0)")
    bg.add_argument("--kawarp-blur", type=int, metavar="0-40",
                    help="Kawase blur passes over the cover before kawarp warps "
                         "it; fewer keeps more of the picture (default 8)")
    bg.add_argument("--kawarp-saturation", type=float, metavar="0-3",
                    help="colour of the kawarp background; 0 is grey (default 1.5)")
    bg.add_argument("--kawarp-scale", type=float, metavar="0.5-4",
                    help="zoom into the kawarp background; past 1 the folds are "
                         "bigger and fewer (default 1.0)")
    bg.add_argument("--bg-dim", type=float, metavar="0-1",
                    help="veil over the background; higher is darker and makes "
                         "the lyrics carry more (default 0.65)")
    bg.add_argument("--viz-dim", type=float, metavar="0-1",
                    help="darkens the visualiser on its own, which Background "
                         "dim does not reach: it is laid over the dimmed wall "
                         "(default 0)")
    bg.add_argument("--bg-motion", type=float, metavar="SCALE",
                    help="drift speed, 0 freezes it entirely (default 1.0)")
    bg.add_argument("--bg-fade", type=float, metavar="SECS",
                    help="how long the background takes to change into another "
                         "one -- a new cover, a new section, a switch of mode, "
                         "and the visualiser arriving over the still wall when "
                         "the track's analysis lands. 0 cuts straight to it, "
                         "which is what it used to do (default 0.6)")
    bg.add_argument("--viz", type=float, metavar="SCALE",
                    help="drive the background blobs from Spotify's analysis of "
                         "the track, or from the song heard as it plays where "
                         "there is none -- they swell on what is sounding and kick "
                         "on the beat; 0 disables (default 0). Layers over any "
                         "background; replaces the mesh, which is the same "
                         "shapes standing still.")
    bg.add_argument("--viz-mode", choices=VIZ_MODES,
                    help="what the visualiser draws. bloom: the drifting blobs, "
                         "swelling on the chord sounding (default). pulse: a ring "
                         "per beat, off the metrical grid alone, which is what "
                         "stays legible on music built out of drums. bars: the "
                         "twelve pitch classes as columns, ordered by fifths. "
                         "tide: slow water rising with the loudness. lines: "
                         "thin waves strung across the twelve. confetti: discs "
                         "thrown on each beat, coloured by the chord. prism: "
                         "a glowing triangle ringed by the twelve. halo: a "
                         "jagged glowing ring swelling with the twelve.")
    bg.add_argument("--beat", type=float, metavar="SCALE",
                    help="pulse the background on the beat, using Spotify's own "
                         "analysis of the track; 0 disables (default 1.0)")


def _effects(fx) -> None:
    """How a line is drawn and moves."""
    fx.add_argument("--align", choices=ALIGNMENTS,
                    type=lambda v: OLD_VALUES.get(v, v),
                    help="base alignment; duet lines always take the other side "
                         "(default left)")
    fx.add_argument("--pop", type=float, metavar="SCALE",
                    help="lift and swell on the syllable being sung, 0 disables "
                         "(default 1.0)")
    fx.add_argument("--rise", type=float, metavar="SCALE",
                    help="lift each word as it is sung and LEAVE it lifted, "
                         "rather than letting it drop back the way --pop does. "
                         "The line settles as a whole once it has passed; 0 "
                         "disables (default 0)")
    fx.add_argument("--line-drop", type=float, metavar="SCALE",
                    help="knock the whole line down a few pixels the moment its "
                         "first word starts and let it ride back up, so a line "
                         "arriving reads as a hit rather than as a light coming "
                         "on; 0 disables and the line lights up where it already "
                         "sits (default 1.0). Only the scrolling stack has an "
                         "entrance to scale -- the pinned renderers do not move "
                         "their lines at all")
    fx.add_argument("--renderer", choices=RENDER_MODES,
                    help="how the lyric column is drawn. flow: the scrolling "
                         "stack, every line one size, the one being sung "
                         "filling syllable by syllable (default). snap: the "
                         "same, but each word takes the sung colour whole "
                         "instead of filling. amll: the stack again, carried "
                         "by a spring per line instead of one scroll, so a "
                         "line change passes down the column as a wave "
                         "(Apple Music-like Lyrics' own movement); the wheel "
                         "does nothing to it. spotlight: the line being sung "
                         "alone, large and centred, with the next one under it. "
                         "karaoke: two lines in the middle of the window, "
                         "alternating, ad-libs under the line they belong to "
                         "and the line coming next brightening as its turn "
                         "arrives. word: one word at a time, very large, with "
                         "any ad-lib under it. cards: a card per line, the "
                         "whole song, scrolling. \"Spicy Lyrics\": the "
                         "Spicy Lyrics extension's own renderer -- springs "
                         "per syllable, letters on held notes, a blurred "
                         "column that scrolls itself; the stack's motion "
                         "knobs do not reach it. Braccato: Better Lyrics' "
                         "renderer -- each word swept in letter by letter "
                         "with a glow, its letters riding a small wave, "
                         "past lines dimmed back, the column scrolling with "
                         "a stagger")
    fx.add_argument("--pop-linger", type=float, metavar="SHARE",
                    help="how long a held word goes on bending after the note "
                         "in the amll renderer: 0 settles it shortly after, 1 "
                         "is AMLL's own length, which runs on into the next "
                         "line (default 0)")
    fx.add_argument("--pop-min", type=float, metavar="SECS",
                    help="only pop syllables held at least this long, so the "
                         "rapid ones stay still; 0 pops every syllable "
                         "(default 0.45)")
    fx.add_argument("--edge", type=float, metavar="SCALE",
                    help="softness of the fill boundary sweeping through each "
                         "word, 0 for a hard edge (default 1.0)")
    fx.add_argument("--focus", type=int, metavar="N",
                    help="show only N lines either side of the active one, "
                         "0 shows all (default 0)")
    fx.add_argument("--line-spacing", type=float, metavar="SCALE",
                    help="gap between lines (default 1.0)")
    fx.add_argument("--roman", choices=ROMAN_MODES,
                    help="romanise lyrics in another script: 'instead' replaces the original, "
                         "'under' sets it in smaller type beneath, filled in sync. "
                         "A reading the source ships is used as it is; where it "
                         "ships none, Japanese is read with pykakasi, Chinese "
                         "with pypinyin, and Korean, Cyrillic, Greek, Arabic, Hebrew, "
                         "Armenian and Georgian by rule (default off)")
    fx.add_argument("--furigana", action=argparse.BooleanOptionalAction, default=None,
                    help="set the reading above the characters it belongs "
                         "to, the way a lyric booklet does: kana over kanji, "
                         "pinyin over hanzi, romaja over Hangul (default off)")
    fx.add_argument("--genius-auto", action=argparse.BooleanOptionalAction, default=None,
                    help="look a human-written romanisation up on Genius for every "
                         "CJK track as it loads, instead of waiting for G. Needs a "
                         "Genius access token (default off)")


def _trolls(fx) -> None:
    """The joke effects, all off by default."""
    fx.add_argument("--clouds", type=float, default=None, metavar="N",
                    help="troll: set every line adrift in a soft cloud, floating "
                         "in from off-screen as it arrives and away again once "
                         "it has passed. N scales the motion (default 0, off)")
    fx.add_argument("--float-up", type=float, default=None, metavar="N",
                    help="troll: let go of every syllable as the voice reaches "
                         "it, so the words lift off the line while they are "
                         "being sung and fade out on the way up, growing as "
                         "they come so they pass over the reader rather than "
                         "away from them. The line empties from the front "
                         "instead of scrolling away, and an interlude's three "
                         "dots go the same way one after another as the break "
                         "runs out. Timed off the song, so a seek brings the "
                         "words back and a pause holds them where they are. N "
                         "scales how fast they go (default 0, off)")
    fx.add_argument("--zero-g", type=float, default=None, metavar="N",
                    help="troll: cut every word loose from its line and let it "
                         "drift, bouncing off the window edges. N scales how fast "
                         "(default 0, off)")
    fx.add_argument("--spin", type=float, default=None, metavar="N",
                    help="troll: spin the word being sung through a full turn, "
                         "over exactly as long as it lasts. N scales how many "
                         "turns (default 0, off)")
    fx.add_argument("--off-by-one", type=float, default=None, metavar="P",
                    help="troll: now and then scroll to the line above or below "
                         "the one being sung, so the words play in time but sit "
                         "a row out of the reading band. P is the chance per "
                         "line, 0 to 1, and a slip that starts tends to last a "
                         "few lines (default 0, off)")
    fx.add_argument("--jelly", type=float, default=None, metavar="N",
                    help="troll: every word of the line being sung bends like a "
                         "held note, however quick -- the amll renderer's "
                         "emphasis on all of them. N is how far (default 0, off)")
    fx.add_argument("--periodic", choices=PT.MODES, default=None,
                    help="troll: spell every word in chemical element symbols, "
                         "'mistake' as mISTaKe, with each symbol's atomic number "
                         "'under' it or at its 'top right'; 'numbers' writes the "
                         "numbers in place of the symbols, with the symbols "
                         "small under them; 'symbols only' and 'numbers only' "
                         "leave the small row out (default off)")
    fx.add_argument("--peppers", type=float, default=None, metavar="N",
                    help="troll: strew hot peppers over every line, each one two "
                         "letters tall, riding along with the words. N is how "
                         "many per line (default 0, off)")
    fx.add_argument("--searching", type=float, default=None, metavar="N",
                    help="troll: every so often lose the words and hunt for "
                         "them, scrolling up and down the whole lyric without "
                         "stopping, several windows a second, before settling "
                         "back on the song. N scales how often, how long and "
                         "how fast (default 0, off)")


def _browse_view(browse) -> None:
    """The browse home screen."""
    browse.add_argument("--browse-now", action=argparse.BooleanOptionalAction, default=None,
                        help="show the now-playing card on the browse home screen "
                             "(default on)")
    browse.add_argument("--browse-art", action=argparse.BooleanOptionalAction, default=None,
                        help="load cover thumbnails in the browse view; off makes it "
                             "text-only and does no image fetching (default on)")


def _sources(src) -> None:
    """Which lyric sources are asked."""
    src.add_argument("--fetch-ahead", type=int, default=None, metavar="N",
                     help="look the lyrics up for this many queued tracks "
                          "before they are reached, up to 7, 0 to do none "
                          "(default %d)" % DEFAULTS["fetch_ahead"])
    src.add_argument("--src-spicy", action=argparse.BooleanOptionalAction, default=None,
                     help="the Spicy Lyrics community's own documents, from "
                          "its API. Always tried first; --no-src-spicy to see "
                          "what the others would give instead (default on)")
    src.add_argument("--src-apple", action=argparse.BooleanOptionalAction, default=None,
                     help="Apple Music's word-timed TTML, by ISRC: lrc.red first, "
                          "then BiniLyrics. Its lines are also what the blends "
                          "put NetEase, QQ or Kugou timing under (default on)")
    src.add_argument("--src-lrcmodel", action=argparse.BooleanOptionalAction,
                     default=None,
                     help="lrc.red's in-house model word sync, for songs Apple "
                          "only line-timed (default on)")
    src.add_argument("--src-amll", action=argparse.BooleanOptionalAction, default=None,
                     help="amll-ttml-db: community word-by-word TTML, matched by "
                          "Spotify id and then by title/artist (default on)")
    src.add_argument("--src-unison", action=argparse.BooleanOptionalAction, default=None,
                     help="Unison: the Better Lyrics community's own database, "
                          "written and voted on by its readers (default on)")
    src.add_argument("--src-qq", action=argparse.BooleanOptionalAction, default=None,
                     help="QQ Music: its lines as well as its word timing, ad-libs "
                          "included, and the timing the Apple+QQ blend lays under "
                          "Apple's lines (default on)")
    src.add_argument("--src-netease", action=argparse.BooleanOptionalAction, default=None,
                     help="NetEase Cloud Music: word-level where it has it, and "
                          "a human-written romanisation on the same clock as the "
                          "lyrics (default on)")
    src.add_argument("--src-kugou", action=argparse.BooleanOptionalAction, default=None,
                     help="Kugou: word-timed KRC, strongest on the Chinese "
                          "catalogue (default on)")
    src.add_argument("--src-kuwo", action=argparse.BooleanOptionalAction, default=None,
                     help="Kuwo: word-timed LRCX, on most songs the same timing "
                          "as QQ Music, asked where QQ has nothing (default on)")
    src.add_argument("--src-lrclib", action=argparse.BooleanOptionalAction, default=None,
                     help="LRCLIB: line-level LRC only, so it is the last resort "
                          "of the databases (default on)")
    src.add_argument("--src-genius", action=argparse.BooleanOptionalAction,
                     default=None,
                     help="Genius: the words with no timing under them at all, "
                          "which is why it sits last -- it can only speak for a "
                          "song nothing else here has, and is only asked where "
                          "nothing else answered. Needs your Genius access token "
                          "(default on)")


def _blends(blends) -> None:
    """Which blends are asked, and whose lines they may use."""
    blends.add_argument("--blend-netease", action=argparse.BooleanOptionalAction,
                        default=None,
                        help="NetEase's word timings under Apple's lines. The "
                             "steadier of the two where both have the song "
                             "(default on)")
    blends.add_argument("--blend-ne-qq", action=argparse.BooleanOptionalAction,
                        default=None,
                        help="the same, with QQ Music asked only about the lines "
                             "NetEase could not place at all (default on)")
    blends.add_argument("--blend-ne-kugou", action=argparse.BooleanOptionalAction,
                        default=None,
                        help="the same again, with Kugou filling those lines "
                             "instead -- a second door rather than a second "
                             "opinion, since QQ and Kugou largely agree but fail "
                             "separately (default on)")
    blends.add_argument("--blend-qq", action=argparse.BooleanOptionalAction,
                        default=None,
                        help="QQ Music's word timings under Apple's lines "
                             "(default on)")
    blends.add_argument("--blend-kugou", action=argparse.BooleanOptionalAction,
                        default=None,
                        help="Kugou's underneath instead, which reach songs QQ's "
                             "do not (default on)")
    blends.add_argument("--blend-ne-kuwo", action=argparse.BooleanOptionalAction,
                        default=None,
                        help="NetEase's word timings with Kuwo filling the lines "
                             "NetEase could not place (default on)")
    blends.add_argument("--blend-kuwo", action=argparse.BooleanOptionalAction,
                        default=None,
                        help="Kuwo's word timings under Apple's lines: mostly QQ's "
                             "numbers, through a door that fails apart from QQ's "
                             "(default on)")
    for name, attr, what in (("apple", "blend_base_apple", "Apple Music's"),
                             ("lrclib", "blend_base_lrclib", "LRCLIB's"),
                             ("genius", "blend_base_genius", "Genius'")):
        blends.add_argument(f"--blend-base-{name}", dest=attr,
                            action=argparse.BooleanOptionalAction, default=None,
                            help=f"let a blend take its lines from {what} "
                                 "(default on)")


def _review(ap) -> None:
    """The review of the document on screen."""
    ap.add_argument("--review-renderer", choices=["keep"] + RENDER_MODES,
                    default=None,
                    help="the renderer to switch to while review marks or the "
                         "review sidebar are on; 'keep' leaves it alone. The "
                         "saved renderer is not changed by the switch")
    ap.add_argument("--review-on-editor", action=argparse.BooleanOptionalAction,
                    default=None,
                    help="start reviewing as soon as the TTML Editor puts a "
                         "document on screen (default off)")
    ap.add_argument("--review-on-ttml", action=argparse.BooleanOptionalAction,
                    default=None,
                    help="start reviewing whenever a TTML is loaded -- "
                         "dropped on the window or given with --fixture "
                         "(default off)")
    ap.add_argument("--review-auto-as", choices=REVIEW_AUTO, default=None,
                    help="how those open the review: beside the lyrics, as "
                         "marks in them, or as the full page (default beside)")
    ap.add_argument("--review-marks", action=argparse.BooleanOptionalAction,
                    default=None,
                    help="mark what is wrong with the lyric on the words as "
                         "they are sung -- the splits no rule would make, the "
                         "pieces running through each other, the characters "
                         "that should not be in a lyric. Any document, yours "
                         "or a source's; press Y for the whole review, where "
                         "a tab or a weight narrows what is marked "
                         "(default off)")


def _around_the_words(ap) -> None:
    """Credits, ad-libs, Discord, and how the window is opened and left."""
    ap.add_argument("--credit-faces", dest="credit_faces_on",
                    action=argparse.BooleanOptionalAction, default=None,
                    help="draw a community sync maker's profile picture after "
                         "their name in the credits (default on)")
    ap.add_argument("--discord", action=argparse.BooleanOptionalAction,
                    default=None,
                    help="show the song and the line being sung on your "
                         "Discord profile, through the Discord app running "
                         "on this machine; what it says is set in Settings ▸ "
                         "Discord (default off)")
    ap.add_argument("--adlibs-with-line", action=argparse.BooleanOptionalAction,
                    default=None,
                    help="amll renderer: keep an ad-lib folded away until its "
                         "line (or the ad-lib itself) starts (default on)")
    ap.add_argument("--adlibs-reorder", action=argparse.BooleanOptionalAction,
                    default=None,
                    help="draw an ad-lib sung 0.3s+ before its line above it; "
                         "off keeps them where the file wrote them (default on)")
    ap.add_argument("--review-adlibs-written", action=argparse.BooleanOptionalAction,
                    default=None,
                    help="keep ad-libs where the file wrote them while "
                         "reviewing only (default off)")
    ap.add_argument("--lone-adlibs", action=argparse.BooleanOptionalAction,
                    default=None,
                    help="draw ad-libs no line is sung with (above the first "
                         "line, between lines, or a run that carries on into "
                         "a gap) as lines of their own (default on)")
    ap.add_argument("--credits-top", action=argparse.BooleanOptionalAction, default=None,
                    help="put the credits above the lyrics, where the song "
                         "starts, instead of under its last line (default off)")
    ap.add_argument("--credits-pin", action=argparse.BooleanOptionalAction, default=None,
                    help="keep the credits on screen at all times: held at the "
                         "bottom edge (the top with --credits-top) until the "
                         "lyrics reach their own place (default off)")
    ap.add_argument("--port-hint", action=argparse.BooleanOptionalAction,
                    default=None, help=argparse.SUPPRESS)
    ap.add_argument("--nav-side", choices=ART_SIDES, default=None,
                    help="which side of the window the settings open on "
                         "(default right)")
    ap.add_argument("--middle-scroll", action=argparse.BooleanOptionalAction,
                    default=None,
                    help="middle click the lyrics to scroll by moving the "
                         "mouse, as on Windows, instead of opening the song's "
                         "Genius page (default off)")
    ap.add_argument("--settings-button", action=argparse.BooleanOptionalAction,
                    default=None,
                    help="show the settings button at the top right "
                         "(default on)")
    ap.add_argument("--update-check", action=argparse.BooleanOptionalAction,
                    default=None, help="look for a new release on GitHub "
                                       "when the window opens (default on)")
    ap.add_argument("--auto-update", action=argparse.BooleanOptionalAction,
                    default=None, help="install a new release by itself and "
                                       "restart (default off)")
    ap.add_argument("--show-changelog", action=argparse.BooleanOptionalAction,
                    default=None, help="show what changed after an update "
                                       "(default on)")
    ap.add_argument("--tray", choices=TR.MODES, default=None,
                    help="an ML icon in the system tray that the window hides "
                         "into while the music plays on: 'close' hides it there "
                         "from the close button and from minimising, 'minimise' "
                         "only from minimising (Wayland never reports one) (default off)")
    ap.add_argument("--instances", choices=TR.INSTANCES, default=None,
                    help="'one': starting Mild Lyrics again brings the open window "
                         "forward instead of opening another; 'many': each start "
                         "opens a window (default many)")
    ap.add_argument("--yt-subs", action=argparse.BooleanOptionalAction, default=None,
                    help="a YouTube video with no lyrics -- in a browser (with "
                         "--any-player) or in Mild Lyrics' own player -- shows its "
                         "subtitles instead, word by word (default on)")
    ap.add_argument("--open-spotify", action=argparse.BooleanOptionalAction,
                    default=None,
                    help="start Spotify through `spicetify auto` when this "
                         "window opens and Spotify is not running, so its "
                         "debug port is on (default off)")
    ap.add_argument("--fold-adlibs", action=argparse.BooleanOptionalAction, default=None,
                    help="draw a shouted line filed as its own line -- \"Yeah\", "
                         "\"Oh, God\" -- as an ad-lib on the line before it, and "
                         "lift a bracketed backing vocal out of the lyric. Only "
                         "on documents NetEase, QQ Music or Kugou had a hand in, "
                         "the three that cannot mark a second voice any other "
                         "way (default on)")


def _picking_a_sync(src) -> None:
    """Which of the answers the sources gave is used."""
    src.add_argument("--spotify-lookup", action=argparse.BooleanOptionalAction,
                     default=None,
                     help="for a song playing somewhere other than Spotify, "
                          "find it in Spotify's catalogue through your signed-in "
                          "Spotify desktop client so Spicy Lyrics' community "
                          "syncs can be fetched for it (default off)")
    src.add_argument("--file-first", action=argparse.BooleanOptionalAction, default=None,
                     help="for a song on this computer, always use the lyrics beside its file or "
                          "in its tags, even where a source has as good or better (default off)")
    src.add_argument("--recognise", action=argparse.BooleanOptionalAction, default=None,
                     help="name a song by its sound (Shazam's lookup) when a player other than "
                          "Spotify gives no usable name for it (default off)")
    src.add_argument("--uncensor", action=argparse.BooleanOptionalAction, default=None,
                     help="put back the letters a clean edit masked out -- "
                          "\"n***a\", \"f**k\", \"****\" -- from a source that "
                          "writes the word. LRCLIB first and Genius behind "
                          "it, asked only for a document that has masks in it "
                          "at all, and only allowed to fill a mask it is "
                          "exactly the shape of (default on)")
    src.add_argument("--skip-people", metavar="A,B", dest="people_skip",
                     default=None,
                     help="never use a sync timed by these people, whichever "
                          "source it turns up on -- names as the credit under "
                          "the lyrics spells them, separated by commas. The "
                          "source itself is untouched: one contributor's "
                          "syncs are not the database they are sitting in")
    src.add_argument("--prefer-people", metavar="A,B", dest="people_pick",
                     default=None,
                     help="take these people's syncs over an equally good one "
                          "from a source you ranked higher. Timing still "
                          "outranks both: a name here cannot put a line-synced "
                          "document on screen over a word-synced one")


def _sung_colour(fx) -> None:
    """The sung text's colour."""
    fx.add_argument("--sung-colour", "--sung-color", dest="sung_colour",
                    metavar="COLOUR",
                    help="colour of sung text: 'white', 'auto' to tint it from "
                         "the cover, or any #rrggbb (default white)")


def _cover_and_player(ap) -> None:
    """The cover, voice chat, the sources' order, the font, and which player is read."""
    ap.add_argument("--art", action=argparse.BooleanOptionalAction, default=None,
                    help="album art panel on wide windows (default on)")
    ap.add_argument("--art-side", choices=ART_SIDES, default=None,
                    help="which edge the album art panel hangs off "
                         "(default left). Independent of --align, which is "
                         "where the words sit in the column that is left")
    ap.add_argument("--volume-bar", action=argparse.BooleanOptionalAction, default=None,
                    help="volume slider beside the cover (default on)")
    ap.add_argument("--listen-badge", action=argparse.BooleanOptionalAction, default=None,
                    help="'N listening along' under the volume slider (default on)")
    ap.add_argument("--voice-volume", type=float, default=None,
                    help="how loud the others are in listen-along voice chat (default 1)")
    ap.add_argument("--voice-denoise", action=argparse.BooleanOptionalAction, default=None,
                    help="take steady noise and key clicks out of what you send in voice "
                         "chat (default on)")
    ap.add_argument("--voice-sense", choices=("low", "normal", "high"), default=None,
                    help="how soft a voice still counts as speaking in voice chat: low "
                         "suits a noisy room, high a quiet voice (default normal)")
    ap.add_argument("--voice-name", default=None,
                    help="the name others see in voice chat (asked when joining)")
    ap.add_argument("--source-list", choices=SOURCE_LISTS, default=None,
                    help="Settings ▸ Sources: 'simple' is the one list of sources, "
                         "'extended' adds Syncs, in order, where each source's word "
                         "and line syncs are placed and switched on their own "
                         "(default: extended if Syncs were ever changed)")
    ap.add_argument("--src-order", metavar="A,B,C", default=None,
                    help="order the lyric sources are consulted in, e.g. "
                         "\"amll,spicy,netease,apple,lrclib\"; unlisted ones keep "
                         "their usual place at the end. The names are "
                         + ", ".join(SRC_DEFAULT))
    ap.add_argument("--font", metavar="FAMILY", default=None,
                    help="font family by name, e.g. \"Segoe UI\" or \"Inter\"; "
                         "empty picks the first of the built-in stack that is "
                         "installed")
    ap.add_argument("--font-where", choices=FONT_WHERE, default=None,
                    help="whether --font draws only the lyrics or the whole "
                         "window (default everywhere)")
    ap.add_argument("--player", choices=["auto", "mpris", "cdp", "smtc", "macos"],
                    default="auto",
                    help="how to read the player: 'cdp' is Spotify's own debug "
                         "port, and the other three are the platform's own "
                         "now-playing service -- 'mpris' the desktop bus on "
                         "Linux, 'smtc' Windows' system media transport, "
                         "'macos' whichever of MediaRemote and Apple Events is "
                         "open on a Mac. All three need no launch flag and work "
                         "with a store build, and none of them carries Spicy "
                         "Lyrics; only the bus carries a volume (default auto)")
    ap.add_argument("--any-player", action=argparse.BooleanOptionalAction,
                    default=None,
                    help="follow whoever is playing rather than Spotify alone: "
                         "a song on YouTube in a browser, a file in mpv, "
                         "anything the platform's own now-playing service knows "
                         "about (default off). Spotify still wins while Spotify "
                         "is playing. A track from anybody else is looked up "
                         "before it goes on screen and only takes the window "
                         "over if a provider has words for it, which is what "
                         "keeps videos out -- nothing in the metadata says "
                         "whether a YouTube tab is playing a single or a "
                         "lecture. All three platforms: the session bus on "
                         "Linux, the media transport on Windows, MediaRemote or "
                         "Apple Events on a Mac")
    ap.add_argument("--song-max", type=float, default=None, metavar="MINUTES",
                    help="the longest a track from another player may be and "
                         "still be taken for a song (default %.0f). The coarse "
                         "half of telling one from a film, an episode or a set; "
                         "only applied where the player says how long the thing "
                         "is, which a browser often does not"
                         % DEFAULTS["song_max"])
    ap.add_argument("--motion-art", action=argparse.BooleanOptionalAction, default=None,
                    help="play the animated cover where Apple Music has one "
                         "(default off; needs ffmpeg)")


def _other_colours(fx) -> None:
    """The glow's colour and the second voice's."""
    fx.add_argument("--glow-colour", "--glow-color", dest="glow_tint",
                    choices=GLOW_TINTS, default=None,
                    help="what colour glows are drawn in: the word's own, or "
                         "white (default word)")
    fx.add_argument("--duet-colour", "--duet-color", dest="duet_colour",
                    metavar="MODE", default=None,
                    help="fill for a duet's second voice: 'white', 'album tint' to lift a second colour "
                         "out of the cover, or any #rrggbb (default white)")


def _wall_and_layout(ap) -> None:
    """Music videos, the visualiser on the cover, and how the page is laid out."""
    ap.add_argument("--true-black", action=argparse.BooleanOptionalAction, default=None,
                    help="let the wall reach pure black where the cover is black: "
                         "no blue-black ink under it, no wash on a black cover "
                         "(default off)")
    ap.add_argument("--vignette", action=argparse.BooleanOptionalAction, default=None,
                    help="darken the top and bottom of the window, and a Kawarp wall's "
                         "corners (default on)")
    ap.add_argument("--music-video", action=argparse.BooleanOptionalAction, default=None,
                    help="show the song's music video as the background when it has one; the "
                         "chosen background otherwise (default off)")
    ap.add_argument("--mv-players", choices=MV.PLAYERS, default=None,
                    help="which players get the music video: Mild Lyrics' own, or all players "
                         "(matched by their sound as heard, else looked up; default Mild Lyrics)")
    ap.add_argument("--mv-speed", type=float, default=None, metavar="MB/s",
                    help="how fast music videos (the current and the next) download (default 2)")
    ap.add_argument("--mv-cuts", choices=MV.CUT_EFFECTS, default=None,
                    help="how a music video's cuts look: flash, dip, zoom, glitch, fade or cut")
    ap.add_argument("--mv-sharpness", choices=MV.SHARPNESS, default=None,
                    help="how wide music video frames are kept: 640, 720p, 1080p, or the "
                         "screen's width up to 1920; Memory use low or minimal keeps 640 "
                         "(default 640)")
    ap.add_argument("--viz-on-video", action=argparse.BooleanOptionalAction, default=None,
                    help="keep the visualiser while a music video is the background (default off)")
    ap.add_argument("--art-viz", choices=ART_VIZ_MODES, default=None,
                    help="what Visualiser on cover draws in place of the cover: "
                         "'halo' or 'ncs', the NCS sphere (default halo)")
    ap.add_argument("--art-halo", action=argparse.BooleanOptionalAction, default=None,
                    help="draw the halo visualiser where the album art sits; it "
                         "rests as a still ring on a track with no pitch analysis "
                         "(default off)")
    ap.add_argument("--view-mode", choices=VIEW_MODES, default=None,
                    help="'regular' gives the cover its own side panel; 'compact' "
                         "puts the song in a top strip and hands the width to the "
                         "lyrics, with the cover shown small beside it (default "
                         "regular)")
    ap.add_argument("--now-playing", dest="np_layout", choices=NP_LAYOUTS,
                    default=None,
                    help="how the song itself is laid out: 'panel' is the cover "
                         "in its own panel beside the lyrics; 'card' puts the "
                         "cover, title and playback on one glass card; 'bar' "
                         "moves them into a bar along the bottom and gives the "
                         "lyrics the full width; 'backdrop' shows the cover only "
                         "as the blurred wall, with a small title and a thin "
                         "progress line (default panel)")
    ap.add_argument("--controls", dest="transport", choices=TRANSPORT_PLACES,
                    default=None,
                    help="where the lyrics page's playback buttons go: 'now "
                         "playing' (in the panel, card or bar), 'bottom on "
                         "hover', 'bottom' (always) or 'off' (default now playing)")


def _timing(ap) -> None:
    """The clock against the sound."""
    ap.add_argument("--out-delay", choices=OD.MODES, default=None,
                    help="own player: take the audio output's delay off the position, "
                         "read from PipeWire (auto, Linux) or not at all (off)")
    ap.add_argument("--unpause-mode", choices=UNPAUSE_MODES, default=None,
                    help="what --unpause-delay means. measured: it is the "
                         "ceiling on the forward leap read off the player at "
                         "an unpause (default). fixed: it IS the hold, taken "
                         "whole every time -- for a player whose leap cannot "
                         "be measured steadily, where a number set by ear "
                         "beats a number read badly")
    ap.add_argument("--unpause-delay", type=float, default=None, metavar="SECS",
                    help="how long the words hold still after an unpause, "
                         "covering the moment the player's audio takes to come "
                         "back. Really the gap between the forward jump the "
                         "player's clock makes on unpausing and the audio it "
                         "kept playing into the pause; measured at 0.095s for "
                         "Spotify (default %.2fs); 0 disables it. NEGATIVE "
                         "pushes the words on instead, for a player whose "
                         "audio starts before it admits to playing -- nothing "
                         "in a position reading can reveal that, so it has to "
                         "be set" % UNPAUSE_DELAY)
    ap.add_argument("--auto-time", action=argparse.BooleanOptionalAction,
                    default=None,
                    help="measure each song's timing against Spotify's analysis "
                         "of it and correct what is found. A track you have "
                         "tuned by hand keeps your figure. The measurement is "
                         "applied as it is read, where it is clear enough and "
                         "small enough to be a sync error at all -- see the "
                         "note where calibrate() was (default on)")
    ap.add_argument("--instant-pause", action=argparse.BooleanOptionalAction, default=None,
                    help="Linux, Spotify over the session bus: a pause from here is silent at once "
                         "(default on). Spotify plays on for 0.26 s after it is told to pause; its "
                         "volume is at 0 for just that long, and it goes on from where you pressed")
    ap.add_argument("--resync", action=argparse.BooleanOptionalAction, default=None,
                    help="let the app nudge the player to keep its clock on its "
                         "audio: a seek after Spotify rolls over to the next track "
                         "by itself, and a seek to the pause point while paused, "
                         "which is silent and is what keeps unpausing from costing "
                         "0.2s of sync (default on; --no-resync to disable). This "
                         "is the manual 'nudge the scrubber' fix, automated.")


def _window(ap) -> None:
    """Files, the settings file, and the window itself."""
    ap.add_argument("--save-dir", default="", metavar="DIR",
                    help=f"where the S key writes .ttml files (default: "
                         f"{SAVE_HOME}, or your Music folder where that "
                         f"cannot be written)")
    ap.add_argument("--no-persist", action="store_true",
                    help=f"do not remember settings in {CONFIG}")
    ap.add_argument("--fullscreen", action="store_true")
    ap.add_argument("--top", action="store_true", help="keep the window above others")
    ap.add_argument("--opacity", type=float, default=1.0, metavar="0-1")


def _battery(ap) -> None:
    """What saving power lowers."""
    ap.add_argument("--power-save", choices=POWER_MODES, default=None,
                    help="laptops: lower the frame rate and player reads to "
                         "save power -- auto does it on battery or with the "
                         "system's battery saver on (default auto)")
    ap.add_argument("--battery-fps", type=float, default=None, metavar="N",
                    help="the frame cap while saving power (default 60)")
    ap.add_argument("--battery-below", type=float, default=None, metavar="PCT",
                    help="auto saves on battery only at or under this charge "
                         "(default 100: always)")
    ap.add_argument("--battery-unfocused", type=float, default=None, metavar="N",
                    help="the frame cap while saving and the window is not "
                         "the active one (default 20)")
    ap.add_argument("--battery-ahead", type=int, default=None, metavar="N",
                    help="fetch ahead while saving, at most (default 1)")
    for k, what, on in (("blur", "depth blur", "on"),
                        ("motion", "background motion", "off"),
                        ("viz", "visualiser and halo", "off"),
                        ("motion-art", "animated cover", "off")):
        ap.add_argument(f"--battery-{k}", action=argparse.BooleanOptionalAction,
                        default=None,
                        help=f"keep the {what} while saving power (default {on})")


def _drawing(ap) -> None:
    """Frame rate, GPU and memory."""
    ap.add_argument("--fps-cap", type=float, default=None, metavar="N",
                    help="ceiling on the animation rate. The frame timer follows "
                         "the refresh rate of the screen the window is on, held "
                         "to this, or to the screen's own rate if that is "
                         "slower. 0 follows the screen's own rate (default 60)")
    ap.add_argument("--gpu", choices=GC.MODES, default=None,
                    help="draw the window with OpenGL instead of on the CPU. "
                         "'auto' does where it has been tested (Linux, Wayland "
                         "only, so far), 'on' tries it anywhere, and either falls back "
                         "to the CPU by itself if it does not start "
                         "(default auto)")
    ap.add_argument("--memory", choices=MM.MODES, default=None,
                    help="how much RAM to use. 'low' streams animated covers "
                         "off disk and keeps small caches, 'more' plays them at "
                         "full frame rate and decodes the next album's ahead, "
                         "'auto' is low at 8GB of RAM or less and normal "
                         "otherwise (default auto)")
    ap.add_argument("--reduce-motion", choices=CALM.MODES, default=None,
                    help="words, lines, background and covers without springs, bounce or drift (auto: as the system asks)")
    ap.add_argument("--frame-ahead", choices=GC.MODES, default=None,
                    help="with GPU drawing on Wayland, draw each frame as soon "
                         "as the last one is shown, so it is ready the moment "
                         "the compositor asks: a window has about 2ms at 240Hz "
                         "before it misses a refresh. One refresh more delay. "
                         "'auto' and 'on' both do it wherever it can run "
                         "(default auto)")
    ap.add_argument("--vblank", choices=VBLANK_MODES, default=None,
                    help="Windows: time each frame on the display's vertical "
                         "blank. 'auto' does when the blank is heard steadily, "
                         "'off' keeps the frame timer (default auto)")


def _debugging(ap) -> None:
    """The debug overlay, a set scene to draw, and an invite handed over."""
    ap.add_argument("--debug", choices=DH.LEVELS, default=None,
                    help="the debug overlay in the window's corner: 'minimal' "
                         "is the frame rate and how long the lyrics took; "
                         "'standard' adds what every source answered and how "
                         "fast, the load's phases and the player; 'full' adds "
                         "the frame timer, caches, memory, the cover and "
                         "startup times. F12 cycles it (default off)")
    ap.add_argument("--snapshot", metavar="PATH",
                    help="debug: render the window to PATH after --snapshot-delay, then exit")
    ap.add_argument("--snapshot-delay", type=float, default=8.0)
    ap.add_argument("--freeze", type=float, metavar="SECS",
                    help="debug: pin the clock to this position instead of following MPRIS")
    ap.add_argument("--track", metavar="ID",
                    help="debug: render this track id instead of what is playing")
    ap.add_argument("--fixture", metavar="TTML",
                    help="debug: put this document on screen and stop asking "
                         "the player anything. --track only seeds the first "
                         "reading -- the pump overwrites it a frame later -- so "
                         "this is what makes a snapshot a snapshot OF something. "
                         "Nothing is cached and the file is not saved for the "
                         "track the way dropping it on the window would be")
    ap.add_argument("--listen", metavar="INVITE",
                    help="listen along with this invite or mild-lyrics:// link; "
                         "handed to the window already open, if there is one")


def _status_bars(bars) -> None:
    """What a status bar asks for."""
    bars.add_argument("--pipe", nargs="?", choices=["text", "json"], const="text",
                      metavar="json",
                      help="print the sung line on each change (json: waybar's "
                           "text/alt/class/tooltip); empty while paused or not running")
    bars.add_argument("--once", action="store_true",
                      help="with --pipe: print the line now and end (tmux)")


def fill_in(args) -> None:
    """Every option not given on the command line set from the saved settings, or its default."""
    saved = {} if args.no_persist else load_settings()

    for key, default in DEFAULTS.items():
        option = "art" if key == "panel" else key

        if hasattr(args, option) and getattr(args, option) is None:
            setattr(args, option, saved.get(key, default))

    args.keymap = dict(saved.get("keymap") or {})
