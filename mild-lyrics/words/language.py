"""What language a lyric is actually in, when the provider's code is wrong or
missing: script first, then each language's function words."""

from __future__ import annotations

import collections
import functools
import re
import unicodedata

ENGLISH = frozenset("""
a about after all am an and any are as at back be because been before but by
can cause come could did do does don't down for from get go going got had has
have he her here him his how i i'm if in is it it's just know let like ll me
more my never no not now of oh on one only or our out over re said say see she
should so some still take tell than that the them then there these they this
through time to too up us ve want was way we well were what when where which
who why will with would you your
""".split())

# The commonest short words of each language in Latin letters, "j'" for one
# written onto the next word. Afrikaans and Catalan are here so that they are
# not taken for Dutch and Spanish.
_COMMON = {
    "en": """
        a about after again ain't all always am an and any are around as at
        away be because been before but by can can't 'cause cause come could
        did didn't do does doesn't don't down ever every feel feeling for from
        get give go going gone gonna got gotta had has have he he's her here
        him his how i i'd i'll i'm i've if in into is isn't it it's just keep
        know let let's like little make me more my myself never no nobody
        nothing now of off oh on one only or our out over right said say see
        she she's should so some someone something still take tell than that
        that's the their them then there there's these they they're thing
        things think this those through 'til time to too under until up us
        wanna want was way we we'll we're we've well were what what's when
        where which who why will with without won't would you you'll you're
        you've your yours""",
    "nl": """
        aan al alle alleen als altijd ben bij daar dan dat de deze die dit doen
        door dus echt een eens en er even gaan geen geef had heb hebben heeft
        heel het hier hij hoe hun iets ik in is ja je jij jou jouw kan kom kon
        laat maar me mee meer met mij mijn moet m'n naar niemand niet niets nog
        nooit nu of om omdat ons ook op over soms staat te tot tussen uit van
        veel voel voor waar waarom want was wat we weer weet wel wie wij wil
        wordt zal ze zeg zei zich zijn zo zoals zonder zou z'n 'k 't 's da's
        'm""",
    "de": """
        aber alle alles als am an auf aus bei bin bis bist da dann das dass
        dein deine dem den der des dich die dir doch du durch ein eine einen
        einer er es für ganz gibt hab habe haben hat hier ich ihr im immer in
        ist ja jetzt kann kein keine kommt mach man mehr mein meine meinen mich
        mir mit nach nicht nichts nie noch nur ob oder ohne schon sein sich sie
        sind so über um und uns unser unsre viel vom von vor war warum was weil
        weiß wenn wer wie wieder will wir wird wo zu zum zur""",
    "fr": """
        à ai alors au aussi aux avec bien c' ça ce ces cette comme d' dans de
        des dit donc du elle en encore es est et était étais être eux faire
        fais fait faut il ils j' je jamais juste l' la là le les leur lui m'
        ma mais me même mes moi mon n' ne ni nos notre nous on ont où ou par
        pas personne peut plus pour pourquoi qu' quand que quel qui quoi rien
        s' sa sais sans se ses si son sont suis sur t' ta te tes toi ton tous
        tout toute toujours très trop tu un une va vais veux vie viens voir
        vous y""",
    "es": """
        a ahora al algo amor aquí así aunque ay bien como cómo con contigo
        cuando de del desde donde dónde dos el él ella en eres es esa ese eso
        esta está están estás este esto estoy fue ha hasta hay he hoy la las le
        lo los más me mi mí mis muy nada ni no nos nunca o para pero por porque
        pa' puede puedo que qué quien quién quiero sé se ser si sí siempre sin
        solo sólo son soy su sus también tan te tengo ti tiene tienes todo
        todos tu tú tus un una va vamos voy y ya yo""",
    "pt": """
        a agora ainda ao aqui as assim até bem com como da das de dela dele
        depois do dos e é ela ele em então era essa esse está estou eu faz foi
        gente há isso já lá mais mas me mesmo meu mim minha muito na nada não
        nas nem no nos nós nossa nosso nunca o onde os ou para pela pelo por
        porque pra pro quando que quem quero se sei sem sempre ser seu só sou
        sua também te tem tenho ti tô todo tu tudo um uma vai você vocês vou
        """,
    "it": """
        a adesso ai al alla anche ancora bene c' che chi ci come con cosa così
        d' da dai dal dalla davvero dei del della delle dentro di dove è e era
        fa forse fra già gli ha hai ho i il in io l' la le lei lo loro lui m'
        ma mai me mi mia mie mio nei nel nella nelle niente no noi non o ogni
        per perché più poi qualcosa quando quello questa questo qui sa sai se
        sei sempre senza si sì so solo sono sta stai sto su sua sul sulla suo
        t' te ti tra tu tua tuo tutta tutti tutto un un' una uno va vai voglio
        """,
    "sv": """
        aldrig alla allt att av bara blir dag då de dem den där det detta dig
        din dina ditt du efter ej eller en ett för från få får går gör ha han
        har här hon honom hos hur i igen in inga ingen inget inte jag kan
        kanske kommer kom man med mer mig min mina mitt mot när nu någon något
        när och också om oss på samma säger sig ska skulle som så till under
        upp ut utan vad var varför vem vi vid vill är över""",
    "no": """
        aldri alle alt at av bare ble blir da de deg dem den der det din dine
        ditt du eg ei en er et etter for fra får går gjør ha han har her hun
        hva hvem hvis hvor hvorfor i igjen ikke ikkje ingen inn jeg kan kom
        kommer med meg mer mi min mine mitt mot må når noe noen nå og også om
        opp oss på sa sammen seg selv sier skal skulle som så til uten ut var
        ved vi vil være""",
    "da": """
        af aldrig alle alt at bare blev bliver da de dem den der det dig din
        dine dit du efter en er et for fra får går gør ha han har her hende
        hun hvad hvem hvis hvor hvorfor i igen ikke ind ingen jeg kan kom
        kommer med meget mere mig min mine mit mod må når nej noget nogen nu
        og også om op os på sammen selv sig siger skal skulle som så til uden
        ud var ved vi vil være""",
    "fi": """
        ei ja jos joka kaikki kanssa kun kuin koko minä mä mun minun mua mulle
        mut mutta mitä miksi missä mikä niin nyt oli olen olet on oo ovat sä
        sun sinä sinun sua sulle se sen siitä sitä tää tämä tän vaan vain vielä
        voi että en enää et hän me ne aina ikinä taas tai""",
    "pl": """
        a ale bez bo by być był była było chcę co coś czy dla do gdy gdzie go
        i ich ja jak jest jestem jesteś już każdy kiedy kto mam mi mnie mną
        może my na nas nic nie niech nigdy o od on ona po pod przez przy sam są
        się swój ta tak tam te tego ten to tu twój ty tylko tym w we więc
        wszystko z za ze znów że żeby""",
    "cs": """
        a ale ani až bez by být byl byla bych co já jak jako jde je jen jenom
        jsem jsi jsme já když kdo kde ke ku ještě už má mám máš mě mi mně můj
        my na nad nám nás ne není nic o od on po pod pro proč před při s se si
        sám tak tam tě ti to tobě tu tvůj ty u v ve víc všechno z za ze že""",
    "hu": """
        a az és hogy nem is egy ez csak de ha én te mi már még meg mert mint
        most ott itt van volt vagy vagyok nekem neked engem téged minden semmi
        sem soha mindig úgy így aki ami ki el fel le be nincs lesz kell""",
    "ro": """
        a al ai am ale ale asta așa ca că când cât ce cei cine cu cum da dar de
        din e ea ei el este ești eu fac fără fi i iar în îmi îți la le lui mă
        mai mea mei meu mi mine nu nici noi o oare pe pentru prin sa să sau se
        și si sunt spre ta tău te tine toate tot tu un una unde va vreau""",
    "tr": """
        ama ben bana beni benim bir biz bu çok da daha de değil en gel gibi
        gün ha hep her hiç için ile kadar kim ki mı mi mu mü ne neden niye o
        olsun olur onu sana sen seni senin sonra şimdi şu var ve ya yok zaman
        artık yine böyle""",
    "id": """
        aku kamu kau ku mu yang dan di ke dari ini itu tak tidak ada akan apa
        bila bukan cinta dalam dengan dia hanya hati jangan jika kan karena
        kita lagi mengapa pada pernah saat sudah telah tapi untuk selalu
        semua seperti ingin bisa biar""",
    "tl": """
        ako ang ano ay ba bakit di ka kang kahit kay ko kong kung lang mga mo
        mong muli na nang ng nga ngayon ni nila nito niya pa pag para pero sa
        siya sana sayo sila tayo wala walang yan""",
    "vi": """
        anh em tôi ta mình không có là và của cho đã đang sẽ người yêu nhau một
        những khi này đó về với trong như còn ơi thì mà được ai đi đến nơi""",
    "af": """
        aan alles as baie by daar dan dat die dis dit ek en gaan gee hart het
        hier hom hulle hy in is jou jy kan kom laat maar met moet my na nie nog
        nou om ons oor op saam sal se sien so soos sy te toe tot uit van vanaand
        vir voel wag was wat weer wees weet wil 'n""",
    "ca": """
        a al amb als aquest aquesta així això com d' de del dels des el els em
        en encara és ets et fins ha hem hi i jo l' la les li m' mai més meu
        meva molt n' no nosaltres o on per però perquè qual quan que què res
        s' sense ser si sóc som són t' tan teu teva tot tots tu un una va vas
        vull""",
}
# "nb" and "nn" are Norwegian.
_AS = {"nb": "no", "nn": "no", "fil": "tl", "in": "id"}

NEAR_ENGLISH = frozenset({"sco", "pcm", "jam", "gd", "ga", "cy", "af", "fy",
                          "lb", "nds", "bar", "gsw", "en-x", "und", "unknown"})

# Codes that say nothing.
NO_CLAIM = frozenset({"und", "unknown", "mis", "mul"})

_WORD = re.compile(r"[^\W\d_]+(?:'[^\W\d_]+)?", re.UNICODE)
_SPOKEN = re.compile(r"'?[^\W\d_]+(?:'[^\W\d_]*)?", re.UNICODE)


def script_of(text: str) -> str:
    """The dominant writing system, by character counts."""
    tally: dict = {}

    for ch in str(text or ""):
        if not ch.isalpha():
            continue

        try:
            name = unicodedata.name(ch)
        except ValueError:
            continue

        for key, mark in (("hangul", "HANGUL"), ("cjk", "CJK"),
                          ("kana", "HIRAGANA"), ("kana", "KATAKANA"),
                          ("cyrillic", "CYRILLIC"), ("arabic", "ARABIC"),
                          ("hebrew", "HEBREW"), ("greek", "GREEK"),
                          ("thai", "THAI"), ("devanagari", "DEVANAGARI"),
                          ("latin", "LATIN")):
            if mark in name:
                tally[key] = tally.get(key, 0) + 1

                break

    if not tally:
        return ""

    return max(tally, key=lambda k: tally[k])


def english_share(text: str) -> float:
    """How much of the text is made of English function words, 0..1."""
    words = [w.lower() for w in _WORD.findall(str(text or ""))]

    if len(words) < 12:
        return 0.0

    return sum(1 for w in words if w in ENGLISH) / len(words)


ENGLISH_AT = 0.20


# A language is named once this share of the words are its own and, counting
# only words the two do not share, it leads every other LEAD times over; a
# claim is overruled where it is led OVERRULED times over.
NAMED_AT, NAMED_LEAD, OVERRULED = 0.15, 1.5, 3.0
FEWEST = 8                          # words, before their language is asked
READ_TO = 6000                      # characters; a text-art line has a million


@functools.lru_cache(maxsize=1)
def _whose() -> dict:
    """{short word: the languages it is one of}."""
    out: dict = {}

    for lang, words in _COMMON.items():
        for w in words.split():
            out.setdefault(w, set()).add(lang)

    return {w: frozenset(langs) for w, langs in out.items()}


@functools.lru_cache(maxsize=16)
def _tally(text: str) -> dict:
    """{languages: the share of the words that are short words of exactly
    those}; empty for a text too short to say. A word sung over and over ("la
    la la") counts a few times, not every time."""
    whose = _whose()
    words = _SPOKEN.findall(text[:READ_TO].lower().replace("\u2019", "'"))

    if len(words) < FEWEST:
        return {}

    most = 2 + len(words) // 25
    out, whole = {}, 0

    for w, n in collections.Counter(words).items():
        n = min(n, most)

        whole += n

        head, mark, _rest = w.partition("'")
        of = (whose.get(w) or whose.get(w.strip("'"))
              or (whose.get(head + mark) if head and mark else None))

        if of:
            out[of] = out.get(of, 0) + n

    return {of: n / whole for of, n in out.items()}


def _apart(tally: dict, lang: str, other: str = "") -> float:
    """The share of the words that are `lang`'s and not `other`'s."""
    return sum(n for of, n in tally.items() if lang in of and other not in of)


def _by_words(text: str) -> str:
    """The language of a text in Latin letters, "" where none stands out."""
    tally = _tally(text)

    for lang in _COMMON:
        if _apart(tally, lang) >= NAMED_AT and all(
                _apart(tally, lang, o) > NAMED_LEAD * _apart(tally, o, lang)
                for o in _COMMON if o != lang):
            return lang

    return ""


def _claim_holds(short: str, got: str, text: str) -> bool:
    """Whether a claim of `short` stands on a text that reads as `got`. A
    language this cannot tell always does."""
    if short in NO_CLAIM:
        return False

    mine, theirs = _FAMILY.get(short), _FAMILY.get(got)

    if mine:
        if _letters(text).get(mine, 0.0) >= 0.03:
            return True                 # kanji alone is Japanese too

        return not theirs and got != "en"       # romanised, perhaps

    if short not in _COMMON:
        return True

    tally = _tally(text)

    return not theirs and (_apart(tally, short, got) * OVERRULED
                           > _apart(tally, got, short))


@functools.lru_cache(maxsize=16)
def check(claimed: str, text: str) -> tuple[str, str]:
    """The language to use and why: (code, reason), reason empty when `claimed`
    stands. Remembered for the last few texts."""
    want = str(claimed or "").strip()
    short = want.lower().replace("_", "-").split("-")[0]
    short = _AS.get(short, short)

    if not short:
        return want, ""

    share = english_share(text)

    if (share >= ENGLISH_AT and short in NEAR_ENGLISH
            and script_of(text) == "latin"):
        return "en", (f"the words are English ({share:.0%} function "
                      f"words) — “{want}” looks like a provider's guess")

    got = guess(text)

    if got and got != short and not _claim_holds(short, got, text):
        return got, f"the words read as “{got}”, not “{want}”"

    return want, ""


# Scripts that name their language, by the first word of a letter's Unicode name.
_BY_SCRIPT = {"HANGUL": "ko", "GREEK": "el", "THAI": "th", "HEBREW": "he",
              "GEORGIAN": "ka", "ARMENIAN": "hy", "BENGALI": "bn",
              "TAMIL": "ta", "TELUGU": "te", "GUJARATI": "gu",
              "GURMUKHI": "pa", "KANNADA": "kn", "MALAYALAM": "ml",
              "DEVANAGARI": "hi"}
# The script each language that has one of its own is written in.
_FAMILY = {v: k for k, v in _BY_SCRIPT.items()} | {
    "ja": "HAN", "zh": "HAN", "yue": "HAN",
    **dict.fromkeys(("ru", "uk", "be", "bg", "sr"), "CYRILLIC"),
    **dict.fromkeys(("ar", "fa", "ur"), "ARABIC")}
_KANA = re.compile(r"[぀-ヿ]")
_KANJI = re.compile(r"[㐀-䶿一-鿿]")


def _cyrillic(text: str) -> str:
    """Which language Cyrillic letters spell, by the ones only it has."""
    low = text.lower()
    has = lambda letters: any(c in low for c in letters)      # noqa: E731

    if has("ў"):
        return "be"

    if has("їєґ") or has("і") and not has("ыэ"):
        return "uk"

    if has("ђћџљњ"):
        return "sr"

    if has("ыэё") and not has("әғқңөұүһ"):
        return "ru"

    return "bg" if has("ъ") and len(low) >= 200 else ""


def _arabic(text: str) -> str:
    """Arabic, Persian or Urdu, by whose letters the text is typed with."""
    n = lambda letters: sum(text.count(c) for c in letters)   # noqa: E731

    if n("ٹڈڑںے") * 100 > len(text):
        return "ur"

    return "fa" if n("یکگچپژ") > n("يكةىأإ") else "ar"


@functools.lru_cache(maxsize=16)
def _letters(text: str) -> dict:
    """{script: its share of the letters}. A block of Hangul, kana or kanji
    says as much as two or three letters, and counts for that."""
    tally: dict = {}

    for ch in text[:READ_TO]:
        if ch.isalpha():
            key = ("LATIN" if ch < "\u0250"
                   else unicodedata.name(ch, "?").replace("-", " ").split()[0])

            if key in ("HIRAGANA", "KATAKANA", "CJK"):
                key = "HAN"

            tally[key] = tally.get(key, 0) + (
                2.5 if key in ("HAN", "HANGUL") else 1)

    whole = sum(tally.values())

    return {k: n / whole for k, n in tally.items()}


def _script_language(text: str) -> str:
    """The language a script other than Latin names, "" for a text in Latin
    letters or a script that several share."""
    letters = _letters(text)
    top = max(letters, key=lambda k: letters[k], default="")
    said = text[:READ_TO]

    if top == "HAN":
        return ("ja" if len(_KANA.findall(said)) * 10
                > len(_KANJI.findall(said)) else "zh")

    if top == "CYRILLIC":
        return _cyrillic(said)

    if top == "ARABIC":
        return _arabic(said)

    return _BY_SCRIPT.get(top, "")


@functools.lru_cache(maxsize=16)
def guess(text: str) -> str:
    """A code for text that came with none, or "" where the words do not make
    it clear."""
    text = str(text or "")
    letters = _letters(text)

    if letters and max(letters, key=lambda k: letters[k]) == "LATIN":
        return _by_words(text)

    return _script_language(text)


# ------------------------------------------------------------ direction
# Every code point whose bidi class is R or AL lies in one of these.
_MAYBE_RTL = re.compile("[\u0590-\u08ff\u200f\ufb1d-\ufeff"
                        "\U00010800-\U00010fff\U0001e800-\U0001efff]")


@functools.lru_cache(maxsize=4096)
def is_rtl(text: str) -> bool:
    """Whether a line reads right to left: more RTL letters than LTR ones,
    counted."""
    if not _MAYBE_RTL.search(text):
        return False                # nothing to count (a 1M-char line did)

    r = l = 0

    for ch in text:
        d = unicodedata.bidirectional(ch)

        if d in ("R", "AL"):
            r += 1
        elif d == "L":
            l += 1

    return r > l


def strong_ltr(text: str) -> bool:
    """A word with left-to-right letters in it and no right-to-left ones."""
    dirs = {unicodedata.bidirectional(ch) for ch in text}

    return "L" in dirs and not dirs & {"R", "AL"}


_RIGHT_JOINING = set("ءآأؤإاةدذ"
                     "رزوٱٲٳٵٶٷ"
                     "ڈډڊڋڌڍڎڏڐ"
                     "ڑڒړڔڕږڗژڙ"
                     "ۀۃۄۅۆۇۈۉۊ"
                     "ۋۍۏ")
ZWJ = "‍"


def _joining_letter(ch: str) -> bool:
    return ("ؠ" <= ch <= "ي" or "ٮ" <= ch <= "ۓ"
            or "ۺ" <= ch <= "ۿ" or "ݐ" <= ch <= "ݿ")


def _last_letter(txt: str):
    for ch in reversed(txt):
        if unicodedata.category(ch) not in ("Mn", "Cf"):
            return ch

    return ""


def joins(a: str, b: str) -> bool:
    """Whether the end of syllable `a` is written joined to the start of `b`,
    so both get a ZWJ and Arabic keeps its connected forms."""
    la = _last_letter(a)
    fb = b[:1]

    return (bool(la) and bool(fb) and _joining_letter(la) and la not in _RIGHT_JOINING
            and _joining_letter(fb) and fb != "ء")
