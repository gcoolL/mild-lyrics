"""Words cut into syllables by spelling, for lines that came with word timing only."""

from __future__ import annotations

VOWELS = "aeiouyàáâäåèéêëìíîïòóôöøùúûüæœ"
HYPHENS = "-\u2011\u2013"
DIGRAPHS = ("th", "ch", "sh", "ph", "wh", "gh", "ck", "qu")
OPENERS = "\"'(¿¡[“‘«「『（【〔〈《〝"

SAID_SYMBOLS = "$%#€£¥&"


def peel(word: str) -> tuple[str, str, str]:
    """`word` as (punctuation before, word, punctuation after); apostrophes
    stay in, spaces and zero-width spaces peel. head + core + tail is always
    the word."""
    core = word
    tail = ""

    while core and not (core[-1].isalnum() or core[-1] == "'"
                        or (core[-1] in SAID_SYMBOLS and len(core) > 1
                            and core[-2].isalnum())):
        tail = core[-1] + tail
        core = core[:-1]

    head = ""

    while core and (core[0] in OPENERS or core[0].isspace()
                    or core[0] == "\u200b"):
        head += core[0]

        core = core[1:]

    return head, core, tail


def syllabify(word: str) -> list[str]:
    """Heuristic English syllable split; pieces always rejoin to the input.
    Punctuation is peeled first, before the hyphen is looked for."""
    head, core, tail = peel(word)

    if (head or tail) and core:
        pieces = syllabify(core)
        pieces[0] = head + pieces[0]
        pieces[-1] = pieces[-1] + tail

        return pieces

    if len(word) > 1 and any(h in word[:-1] for h in HYPHENS):
        chunks, buf = [], ""

        for ch in word:
            buf += ch
            if ch in HYPHENS:
                chunks.append(buf)

                buf = ""

        if buf:
            chunks.append(buf)

        pieces: list[str] = []

        for chunk in chunks:
            mark = chunk[-1] if chunk[-1] in HYPHENS else ""
            body = chunk[:-1] if mark else chunk
            got = syllabify(body) if body else []

            if not got:
                if pieces:
                    pieces[-1] += mark
                else:
                    pieces.append(mark)

                continue

            got[-1] += mark
            pieces.extend(got)

        while len(pieces) > 1 and all(c in HYPHENS for c in pieces[0]):
            pieces[1] = pieces[0] + pieces[1]

            pieces.pop(0)

        return pieces

    lw = word.lower()
    n = len(word)

    if n <= 3:
        return [word]

    groups, i = [], 0

    while i < n:
        if lw[i] in VOWELS:
            j = i

            while j + 1 < n and lw[j + 1] in VOWELS:
                j += 1

            groups.append((i, j))

            i = j + 1
        else:
            i += 1

    final_le = (
        n >= 4 and lw.endswith("le") and lw[-3] not in VOWELS and lw[-3].isalpha()
    )
    silent = -1

    if not final_le and len(groups) > 1:
        if lw.endswith("e"):
            silent = n - 1
        elif lw.endswith("ed") and n > 3 and lw[-3] not in "td":
            silent = n - 2
        elif lw.endswith("es") and n > 3 and lw[-3] not in "sxzcg" \
                and lw[-4:-2] not in ("ch", "sh"):
            silent = n - 2

    if silent >= 0 and groups and groups[-1] == (silent, silent):
        groups.pop()

    if len(groups) < 2 and not final_le:
        return [word]

    cuts = []

    for k in range(len(groups) - 1):
        end_v, start_next = groups[k][1], groups[k + 1][0]
        units, at = [], end_v + 1

        while at < start_next:
            step = 2 if (lw[at:at + 2] in DIGRAPHS and at + 2 <= start_next) else 1

            units.append(at)
            at += step

        if not units:
            cut = start_next
        elif len(units) == 1:
            cut = units[0]
        else:
            cut = units[len(units) // 2]

        if cut > (cuts[-1] if cuts else 0):
            cuts.append(cut)

    if final_le:
        cuts = [c for c in cuts if c < n - 3] + [n - 3]

    pieces, prev = [], 0

    for c in cuts:
        if c > prev:
            pieces.append(word[prev:c])

            prev = c

    pieces.append(word[prev:])

    out: list[str] = []

    for p in pieces:
        if out and not any(ch in VOWELS for ch in p.lower()):
            out[-1] += p
        else:
            out.append(p)

    while len(out) > 1 and not any(ch in VOWELS for ch in out[0].lower()):
        out[1] = out[0] + out[1]

        out.pop(0)

    return out or [word]


def split_syllables(syls: list[tuple], mode: str = "none", threshold: float = 0.7) -> list[tuple]:
    """Optionally subdivide whole words, interpolating times by length: "none"
    (the default), "long" (held past `threshold`) or "all". Existing splits
    untouched."""
    if mode == "none":
        return syls

    out = []

    for i, (s, e, txt, part) in enumerate(syls):
        prev_part = syls[i - 1][3] if i > 0 else False
        core = txt.strip()

        if part or prev_part or e <= s or not core:
            out.append((s, e, txt, part))
            continue

        if mode == "long" and (e - s) < threshold:
            out.append((s, e, txt, part))
            continue

        pieces = syllabify(core)

        if len(pieces) < 2:
            out.append((s, e, txt, part))
            continue

        lead = txt[: len(txt) - len(txt.lstrip())]
        tail = txt[len(txt.rstrip()):]
        total = sum(len(p) for p in pieces)
        t = s

        for k, p in enumerate(pieces):
            last = k == len(pieces) - 1
            end = e if last else t + (e - s) * len(p) / total
            text = (lead if k == 0 else "") + p + (tail if last else "")

            out.append((t, end, text, part if last else True))

            t = end

    return out
