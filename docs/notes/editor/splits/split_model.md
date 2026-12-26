# `editor/splits/split_model.py`

## 2026-12-23 — the Learned split rule

Goal: cut English the way it is cut by hand (may|be, what|e|ver), and let a word
have several right ways (gam|bling, gam|b|ling). English only; Dutch has rules of
its own (syllables.md) and other languages use the sung rule.

**The model.** Every piece a word could be cut into is scored by its letters, its
shape and the seam it ends on; a way to cut the word is the sum of its pieces, so
each way has a chance of its own. Ways with at least 0.3 of the best one's odds
pass, four at most; one that is not the best has to be singable, so no fla|mes or
x|xx. An opening y before a vowel is a vowel (hy|e|na, cry|o; not bye). The seam also sees where the sung rule cuts, and where two
words, or a word and an ending or prefix, meet (blue|print, close|ly). Around
10,000 weights, 22 exceptions and the word list, 157 KB of JSON; about 0.1 ms a
word; no package needed. Without the file the sung rule answers.

**What it learned from.** 142 English songs split by hand (2,059 split words) and
the shared list.

- The shared list replaces a word's ways outright, as it does when splitting.
- A word left whole is no evidence against a cut (maybe: 18 cut, 16 whole), except
  with one vowel sound (fire, tired), where whole counts as one of the ways.
- The commonest way is the usual one; another counts from two songs up, and then
  always passes. Ties are left out. A way used in one song passes only where the
  model finds it likely: 70 such ways do not.
- Cuts that follow a held note are left out: a piece with no vowel (n|i|ght) that
  is not a sung l, r or n, or a silent e or -ed by itself (do|ne, burn|ed).
- Kept corrections are not learned from: some are one-off or mistaken.

**Measured** (share of hand-split words whose first answer is a hand way):

- Word families held out (talking with talkin'), 2,059 words: Learned 83.7%,
  Sung 79.1%, Hyphen 47.4%.
- As it is used, whole songs held out and the shared list on, 6,345 split words as
  sung: Learned 91.2%, Sung 88.9%, Sung without the list 81.8%. Words split in
  another song before (4,044): Learned 93.2%, Sung 90.9%, and the hand's own usual
  way 92.6%, so there is nothing left to gain there. New words (2,301): Learned
  87.6%, Sung 85.4%.
- Shared list held out, 231 words: Learned 59.7%, Sung 23.8%.
- With its own entries held out, "maybe" puts may|be second, and "whatever" and
  "gambling" lose what|e|ver and gam|b|ling: the answers for these come from the
  songs, the shared list and `NAMED` in the trainer, which settles a three-way tie
  for "whatever".
- Review findings on splits in the English songs: 695 under Sung, 283 under
  Learned.

Much of what is left is a word split two ways across songs, which no single first
answer can match.

**Where it is used.** `split_method` "learned" is the default, and a stored "sung"
is moved to it once (`split_learned_1223`), because Auto split saved the rule each
time it ran. Order: this song's choice, a kept correction, the shared entry, the
model. `is_accepted` and `ways_for` take the method, so a re-split and the review
leave a passing way alone and the preview lists the others. The Split word window
has a button for each (`syllables.offers`: kept, shared, then the model's). Only
kept and shared words ask which way during Auto split. The review's "auto" is
Learned for English and Dutch. The player's own splitting is unchanged.

**Words asked for.** 2026-12-24: words can be split by hand outside a song, on a
page with a list from `splitmodel/ask.py words`: 360 the model is least sure of,
common ones first, two new for each one already cut both ways. `ask.py take` brings
the answers into `answers.json`, which training reads. The shared list still comes
first. An answer is final: its ways pass and no others. Other people's songs are
read only for which words exist.

The first 360 answers changed the first guess on 71 words and gave several ways for
31. Held out, before and after training on the other answers (weight 2.5 each, tried
at 1 as well):

- the answers themselves: 74.4% to 83.3% (Sung 68.9%);
- words split in the songs and not asked about: 84.1% to 85.1%;
- the shared list: 62.3% to 64.9%;
- whole songs, as it is used: 91.1% to 92.6%, and their new words that were not
  asked about 87.9% to 89.7%.

The second 360 were rarer, and 43 were words whose cut in a song went against the
model; most of those cuts were changed. The first guess was right on 306 of the 317
new ones. Held out, with 360 and with 720: the second set 93.6% to 94.2%, words
split in the songs 87.0% to 87.5%, the shared list 66.2% to 69.3%, whole songs 92.6%
to 92.9%. More of the same would add little.

A word with an added 's, or a silent -s or -d, is cut as the word without it
(`stem`): life's, ca|reer's, li|ars, ma|naged. Not after a hiss or a t or d, where
it is a syllable (face's, wan|ted), and not where the word was split another way by
hand (con|ti|nues): the trainer keeps those as exceptions. A word like gamblin' also
has the ways of gambling.

**Syllable counts.** 2026-12-24: of 450 words cut wrong on whole songs held out, 192
were an older cut in a song against a newer answer, 98 the shared list against a
song, and 160 the model's own. For those, the CMU Pronouncing Dictionary (BSD) says
how many syllables a word has; one of its counts was the hand one on 687 of the 690
answers it holds. The trainer adds 2 to the log odds of a way with a right count and
drops the ways that then fall under the ratio. Held out: answers 90.6% to 92.6%, the
shared list 66.7% to 71.9%, new words of a song 92.8% to 93.5%, whole songs 93.0% to
93.2%. Keeping the wrong counts as second ways found hardly more of the hand ones and
offered more bad ones.

The dictionary itself is not shipped. `counted` in the JSON holds the 4,918 words
whose answer it changes, out of the English word list and the words sung in any song
here; the rest of it is surnames. A song's own cuts and the page's answers still win
over it, as exceptions. A longer list of known words, tried alone, did nothing.

Still wrong at times: a seam between two words (`swee|theart` unless its count or its
halves are known), and a way with the right number of pieces in the wrong place.

**One song is a hint.** 2026-12-25: a cut made in a single song was taught as the only
right way (stu|dio, septem|ber, un|forgivin', mas|sacre), though it may only follow that
song's singer. Now a word is settled by the shared list, an answer, or the same cut in
two songs. The model is fitted on those first; a one-song cut then trains it only where
it has a right syllable count and the first fit finds it passable, and it is never an
exception. On 93 words cut in one song and answered since, the song's cut was right for
58% and the model for 93%.

**What the pronunciation decides.** A right syllable count now adds 6, and a word that
is never one syllable is not left whole (na|ked, qui|et). Where a word sounds like two
words end to end, a seam there adds 12: week|end, print|out, a|blaze, firm|ly. Apart
from endings that take the consonant (tal|king) this held for 190 of about 192 hand
cuts. Lip + stick and lips + tick sound the same, so the s goes with the second word. A
compound the dictionary has not is said as its two halves (doom|scrol|ling). Letters
said by name are cut one by one (D|N|A).

**Second ways.** A last i may run into its vowel (stu|di|o, stu|dio), and an unstressed
vowel before r or l may be dropped: his|to|ry, his|tory; me|mo|ries, me|mories. The
consonant joins what follows, or an open syllable before it when it is one letter and
an e (e|ve|ry, eve|ry). These pass beside an answer as well. Stressed vowels do not
drop (au|ro|ra). Where both forms pass the fuller goes first (me|mo|ry, me|mory), also
where the dictionary has only the short one (cho|co|late, as|pi|rin). Allowing any extra
syllable was tried and dropped: an|ti|que.

**Spelling.** No seam inside qu, ck, ee, oo, an opening eu or Mc. New features: a stop
and its l or r kept together (83 hand cuts to 7), and a piece opening with letters no
syllable opens with (fir|mly).

First guess right with word families held out, two seeds: answers 93.3% before, 96.7%
and 96.7% now; the shared list 76.2% before, 86.6% and 86.2% now. The first figures are
one seed. New words of songs held out, 1,325: 88.8% before, 91.5% now.

**Cruel.** 2026-12-26: the two songs that have the word sing it whole, so the model knew no
other way. `cruel` / `cru|el`, `cruel|ty` / `cru|el|ty` and `cruel|ly` / `cru|el|ly` are now
answers in `answers.json` and the model is retrained; cruelties follows. Held out, words cut
by hand go from 92.4% to 92.7% and the shared list from 229 to 228 of 263.

**Near ties.** Each retraining trades the first and second way of some words outside the songs
and lists (chop|ra, cho|pra). Of the known ones it turned family to fa|mily, fa|mi|ly (0.52 to
0.47), which is the order of the shared list and of the answer for family's. Tried and dropped:
the syllable counts for listed words as well, to hold such ties. The first way was then the
list's on 249 of 262 words, against 255.

**Retraining.** The trainer reads the songs and is kept outside the repository
(`splitmodel/train.py` in the archive): no argument for the held-out test,
`--by-song` for the whole-song one, `--write` for the JSON. The Android app has
its own port of the splitter and does not have these rules yet.
