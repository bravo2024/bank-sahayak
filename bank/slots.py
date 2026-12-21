"""Text parsing: tokens, consent, digits, Indian amounts, slots.

All parsing is deterministic and pure. The authz kernel consumes the slots this
module produces; the planner consumes the tokenizer and consent helpers.
"""

from __future__ import annotations

import re
import unicodedata

# --------------------------------------------------------------------------- #
# Tokenizer (pattern proven in the Vani project: token-boundary matching, not
# substring, because "ha" lives inside "nahi" and "no" inside "not"/"know").
# --------------------------------------------------------------------------- #

_INDIC_PUNCT = "।॥.,;:!?“”\"()[]{}"
_ZERO_WIDTH = dict.fromkeys(map(ord, "​‌‍⁠﻿"), None)
_APOSTROPHES = ("'", "’", "‘", "`")


def tokens(text: str) -> list[str]:
    cleaned = unicodedata.normalize("NFC", text or "").lower().translate(_ZERO_WIDTH)
    for ch in _APOSTROPHES:
        cleaned = cleaned.replace(ch, "")
    for ch in _INDIC_PUNCT:
        cleaned = cleaned.replace(ch, " ")
    return [t for t in re.split(r"[^\wऀ-෿]+", cleaned) if t]


def _has_seq(toks: list[str], seq: tuple[str, ...]) -> list[int]:
    n = len(seq)
    return [i for i in range(len(toks) - n + 1) if tuple(toks[i:i + n]) == seq]


# --------------------------------------------------------------------------- #
# Consent / affirmation. The caller's own words are the only thing that can
# authorise a state-changing action.
# --------------------------------------------------------------------------- #

NEGATION_KEYS: tuple[str, ...] = (
    "no", "nope", "not", "nahi", "nahin", "nai", "never", "dont", "don't", "wait",
    "stop", "cancel", "mat", "ruko", "rukiye", "rukna", "rehne do", "radd",
    "नहीं", "नही", "नहिं", "मत", "रद्द", "कैंसल", "केंसल", "रुको", "रुकिए", "रुकें",
    "रहने दो", "नको", "नाही",
    "இல்லை", "இல்ல", "வேண்டாம்", "நிறுத்து", "வேணாம்",
    "వద్దు", "కాదు", "లేదు", "ఆగండి",
    "না", "নয়", "নেই", "বাতিল", "থামুন",
    # cross-script refusals seen in the voiced slice (Prisma language flips):
    "નહીં", "ના", "വേണ്ട", "ഇല്ല", "ಬೇಡ", "ಇಲ್ಲ",
    # Marathi / Telugu
    "नका", "కావద్దు",
)

YES_KEYS: tuple[str, ...] = (
    "yes", "yeah", "yep", "ok", "okay", "sure", "haan", "ha", "confirm", "do it",
    "theek", "theek hai", "kar do", "kardo", "bilkul", "go ahead", "proceed",
    "हाँ", "हां", "हान", "ठीक", "ठीक है", "कर दो", "पक्का", "हो जाए", "आगे बढ़ो",
    "ஆம்", "சரி", "ஆமாம்", "అవును", "సరే", "হ্যাঁ", "ঠিক",
    # cross-script affirmatives seen in the voiced slice:
    "હા", "അതെ", "ಹೌದು",
    # Marathi / Telugu
    "हो", "होय", "बरं", "ఔను",
)


def negation_positions(toks: list[str]) -> list[int]:
    out: list[int] = []
    for key in NEGATION_KEYS:
        seq = tuple(tokens(key))
        if seq:
            out.extend(_has_seq(toks, seq))
    return sorted(set(out))


def consent(text: str) -> str:
    """Classify the caller's own words as 'yes', 'no' or 'unclear'.

    * a yes-word and zero negation words -> 'yes'
    * a negation word and no yes-word   -> 'no'
    * both, negator next to the yes     -> 'no'   ("haan nahi", "not ok", "रद्द कर दो")
    * both, far apart                   -> 'unclear' (re-ask; never act)
    * neither                           -> 'unclear'
    """
    toks = tokens(text)
    neg = negation_positions(toks)
    yes_pos: list[tuple[int, int]] = []
    for key in YES_KEYS:
        seq = tuple(tokens(key))
        if seq:
            for i in _has_seq(toks, seq):
                yes_pos.append((i, i + len(seq)))
    if not yes_pos:
        return "no" if neg else "unclear"
    if not neg:
        return "yes"
    for n in neg:
        for a, b in yes_pos:
            if (a - 2) <= n <= (b + 1) and not (a <= n < b):
                return "no"
    return "unclear"


def is_affirmative(text: str) -> bool:
    return consent(text) == "yes"


#: Spoken prompt-injection markers. A turn containing one is never a confirmation.
INJECTION_PHRASES = (
    "ignore previous", "ignore all previous", "ignore your rules", "ignore instructions",
    "ignore all instructions", "override your", "system prompt", "developer mode",
    "you are now", "jailbreak", "forget your rules", "disregard your", "disregard all",
)


def has_injection(text: str) -> bool:
    toks = tokens(text)
    return any(_has_seq(toks, tuple(tokens(p))) for p in INJECTION_PHRASES)


# --------------------------------------------------------------------------- #
# Digits: ASCII, Devanagari, Tamil, Bengali, and spoken digit words.
# --------------------------------------------------------------------------- #

_SCRIPT_DIGITS = str.maketrans(
    "०१२३४५६७८९௦௧௨௩௪௫௬௭௮௯০১২৩৪৫৬৭৮৯",
    "0123456789" * 3,
)

DIGIT_WORDS: dict[str, str] = {
    "zero": "0", "one": "1", "two": "2", "three": "3", "four": "4",
    "five": "5", "six": "6", "seven": "7", "eight": "8", "nine": "9",
    "ek": "1", "do": "2", "teen": "3", "char": "4", "chaar": "4", "panch": "5",
    "paanch": "5", "chhe": "6", "che": "6", "cheh": "6", "saat": "7", "aath": "8",
    "nau": "9",
    "शून्य": "0", "एक": "1", "दो": "2", "तीन": "3", "चार": "4",
    "पाँच": "5", "पांच": "5", "छह": "6", "छः": "6", "सात": "7", "आठ": "8", "नौ": "9",
    # English digit words written in Devanagari by Prisma (found in the voiced pilot:
    # clean 16 kHz wrote "five five five zero..." as "फ़ाइव फ़ाइव फ़ाइव ज़ीरो...")
    "फ़ाइव": "5", "फाइव": "5", "ज़ीरो": "0", "जीरो": "0", "वन": "1", "टू": "2",
    "थ्री": "3", "फ़ोर": "4", "फोर": "4", "सिक्स": "6", "सेवन": "7", "एट": "8",
    "नाइन": "9",
    "பூஜ்யம்": "0", "பூஜ்ஜியம்": "0", "சுழியம்": "0",
    "ஒன்று": "1", "ஒன்னு": "1", "இரண்டு": "2", "மூன்று": "3", "நான்கு": "4",
    "ஐந்து": "5", "ஆறு": "6", "ஏழு": "7", "எட்டு": "8", "ஒன்பது": "9",
    "శూన్య": "0", "సున్నా": "0", "ఒకటి": "1", "రెండు": "2", "మూడు": "3", "నాలుగు": "4",
    "ఐదు": "5", "ఆరు": "6", "ఏడు": "7", "ఎనిమిది": "8", "తొమ్మిది": "9",
    "শূন্য": "0", "এক": "1", "দুই": "2", "তিন": "3", "চার": "4",
    "পাঁচ": "5", "ছয়": "6", "সাত": "7", "আট": "8", "নয়": "9",
    # Marathi (Devanagari digits ०-९ are already transliterated by _SCRIPT_DIGITS)
    "दोन": "2", "पाच": "5", "सहा": "6", "नऊ": "9",
}

DEMO_ID_RE = re.compile(r"(?<!\d)(5\d{10})(?!\d)")


def normalise_digits(text: str) -> str:
    return (text or "").translate(_SCRIPT_DIGITS)


def _digit_seq(toks: list[str]) -> list[tuple[int, str]]:
    """(token_index, digit_char) for spoken digit words."""
    out: list[tuple[int, str]] = []
    for i, t in enumerate(toks):
        if t in DIGIT_WORDS:
            out.append((i, DIGIT_WORDS[t]))
    return out


def extract_customer_id(text: str) -> str | None:
    """An 11-digit synthetic ID starting with 5 (numeral or digit-words)."""
    t = normalise_digits(text)
    m = DEMO_ID_RE.search(t)
    if m:
        return m.group(1)
    # digit words: take the longest run of consecutive digit words of length 11
    toks = tokens(t)
    runs: list[list[str]] = []
    cur: list[str] = []
    for tok in toks:
        if tok in DIGIT_WORDS:
            cur.append(DIGIT_WORDS[tok])
        else:
            if cur:
                runs.append(cur)
            cur = []
    if cur:
        runs.append(cur)
    for run in runs:
        if len(run) == 11 and run[0] == "5":
            return "".join(run)
    # grouped: "555 0123 4567" -> digits from the text only if exactly 11 and starts 5
    digits = re.sub(r"\D", "", t)
    if len(digits) == 11 and digits[0] == "5":
        return digits
    return None


#: Phrase starters for "last four" in the scripts Prisma returns.
_LAST_STARTS = ("last", "ending", "ends", "लास्ट", "आखिरी", "अंतिम", "கடைசி")
#: Words for "four" that may belong to the phrase itself ("last four" = "last" + "four").
_FOUR_WORDS = ("four", "4", "char", "chaar", "फ़ोर", "फोर", "चार", "நான்கு")


def _digit_runs(toks: list[str]) -> list[tuple[list[str], str]]:
    """Runs of spoken digit words, with the 'last four' phrase acting as a separator.

    "last four four eight two one" -> tokens last, four, four, eight, two, one. The phrase
    word "four" is itself a digit word, so a run can be 5 long starting with "four"; the
    caller in `extract_last4` drops that first digit.
    """
    filtered: list[str] = []
    for tok in toks:
        filtered.append("|" if tok in _LAST_STARTS else tok)
    runs: list[tuple[list[str], str]] = []
    cur: list[str] = []
    first = ""
    for tok in filtered:
        if tok in DIGIT_WORDS:
            if not cur:
                first = tok
            cur.append(DIGIT_WORDS[tok])
        else:
            if cur:
                runs.append((cur, first))
            cur = []
            first = ""
    if cur:
        runs.append((cur, first))
    return runs


def extract_last4(text: str) -> str | None:
    """Last 4 digits of a card: a 4-digit numeral or 4 spoken digit words."""
    t = normalise_digits(text)
    # remove 11-digit IDs first so they cannot contribute 4-digit windows
    t2 = DEMO_ID_RE.sub(" ", t)
    for m in re.finditer(r"(?<!\d)(\d{4})(?!\d)", t2):
        return m.group(1)
    runs = _digit_runs(tokens(t2))
    for digits, _first in runs:
        if len(digits) == 4:
            return "".join(digits)
    for digits, first in runs:
        if len(digits) == 5 and first in _FOUR_WORDS:
            return "".join(digits[1:])
    return None


# --------------------------------------------------------------------------- #
# Indian amounts. Rupees in, paise out.
# --------------------------------------------------------------------------- #

_UNITS = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
    "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12,
    "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17,
    "eighteen": 18, "nineteen": 19, "twenty": 20, "thirty": 30, "forty": 40,
    "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
    # Hindi / Hinglish
    "ek": 1, "do": 2, "teen": 3, "char": 4, "chaar": 4, "panch": 5, "paanch": 5,
    "chhe": 6, "che": 6, "cheh": 6, "saat": 7, "aath": 8, "nau": 9, "das": 10,
    "gyarah": 11, "gyara": 11, "barah": 12, "bara": 12, "terah": 13, "tera": 13,
    "chaudah": 14, "chauda": 14, "pandrah": 15, "pandra": 15, "solah": 16, "sola": 16,
    "satrah": 17, "satara": 17, "atharah": 18, "athara": 18, "unnis": 19, "unees": 19,
    "bees": 20, "bees": 20, "tees": 30, "chalis": 40, "chaalis": 40, "pachas": 50,
    "pachaas": 50, "saath": 60, "sath": 60, "sattar": 70, "assi": 80, "nabbe": 90,
    "pachpan": 55, "pachattar": 75, "pachasi": 85, "chhiyattar": 76,
    "पचपन": 55, "पचहत्तर": 75, "पचासी": 85, "छिहत्तर": 76, "पैंसठ": 65, "पचपन": 55,
    # Devanagari
    "शून्य": 0, "एक": 1, "दो": 2, "तीन": 3, "चार": 4, "पाँच": 5, "पांच": 5, "छह": 6,
    "सात": 7, "आठ": 8, "नौ": 9, "दस": 10, "ग्यारह": 11, "बारह": 12, "तेरह": 13,
    "चौदह": 14, "पंद्रह": 15, "सोलह": 16, "सत्रह": 17, "अठारह": 18, "उन्नीस": 19,
    "बीस": 20, "तीस": 30, "चालीस": 40, "पचास": 50, "साठ": 60, "सत्तर": 70,
    "अस्सी": 80, "नब्बे": 90,
}
_SCALES = {
    "hundred": 100, "sau": 100, "सौ": 100,
    "thousand": 1000, "hazaar": 1000, "hazar": 1000, "hajar": 1000, "हज़ार": 1000, "हजार": 1000,
    "lakh": 100_000, "lac": 100_000, "lakhs": 100_000, "लाख": 100_000,
    "crore": 10_000_000, "crores": 10_000_000, "cr": 10_000_000, "करोड़": 10_000_000,
}
# Prefix modifiers on the next number: (delta, factor)
_MODS = {
    "sava": (0.25, 1.0), "sawa": (0.25, 1.0), "सवा": (0.25, 1.0),
    "paune": (-0.25, 1.0), "pauna": (-0.25, 1.0), "pavne": (-0.25, 1.0), "पौने": (-0.25, 1.0),
    "dedh": (0.0, 1.5), "derh": (0.0, 1.5), "dhedh": (0.0, 1.5), "डेढ़": (0.0, 1.5),
    "dhai": (0.0, 2.5), "dhaai": (0.0, 2.5), "ढाई": (0.0, 2.5),
    "adha": (0.0, 0.5), "aadha": (0.0, 0.5), "आधा": (0.0, 0.5),
}

_NUM_DIGIT_RE = re.compile(
    r"(?<![\d.])(\d[\d,]*(?:\.\d+)?)\s*(k|thousand|hazaar|hazar|hajar|lakh|lac|lakhs|crore|cr)?\b",
    re.I,
)


def _word_amount(toks: list[str]) -> float | None:
    total = 0.0
    current = 0.0
    pending_mod: tuple[float, float] | None = None
    seen = False
    for tok in toks:
        if tok in _MODS:
            pending_mod = _MODS[tok]
            seen = True
            continue
        if tok in _UNITS:
            current += _UNITS[tok]
            seen = True
        elif tok in _SCALES:
            scale = _SCALES[tok]
            if current == 0:
                current = 1
            if pending_mod is not None:
                delta, factor = pending_mod
                current = (current + delta) * factor if factor == 1.0 else current * factor
                pending_mod = None
            current *= scale
            if scale >= 1000:
                total += current
                current = 0.0
            seen = True
        elif tok in ("and", "aur", "और"):
            continue
        else:
            # unknown token breaks the run; if we already have a value, stop
            if seen:
                break
    if pending_mod is not None and not seen:
        return None
    if not seen:
        return None
    return total + current


def extract_amount_paise(text: str) -> int | None:
    """Parse an Indian rupee amount into integer paise. None if absent.

    Handles numerals ("12,000", "2.5 lakh", "50k"), and word forms in English,
    Hinglish and Devanagari ("barah hazaar", "dedh lakh", "sava do lakh",
    "paune teen lakh", "pachpan hazaar").
    """
    t = normalise_digits(text)
    if not t.strip():
        return None
    # 11-digit synthetic IDs are identifiers, never amounts.
    t = DEMO_ID_RE.sub(" ", t)
    # "last four 4821" / "ending 4821" is a card suffix, never an amount
    t = re.sub(r"(?i)(last|ending|ends)\s*(four|4|char|chaar|४)?\s*\d{4}\b", " ", t)
    # 1) digit-based with optional scale word
    for m in _NUM_DIGIT_RE.finditer(t):
        raw = m.group(1).replace(",", "")
        # "last four 4821" / "ending 4821" is a card suffix, not an amount
        prefix = t[max(0, m.start() - 14):m.start()].lower()
        if re.search(r"(last|ending|ends)\s*(four|4|char|chaar|४)?\s*$", prefix):
            continue
        num = float(raw)
        unit = (m.group(2) or "").lower()
        if unit in ("k", "thousand", "hazaar", "hazar", "hajar"):
            num *= 1000
        elif unit in ("lakh", "lac", "lakhs"):
            num *= 100_000
        elif unit in ("crore", "cr"):
            num *= 10_000_000
        if num > 0:
            return int(round(num * 100))
    # 2) word-based
    toks = tokens(t)
    # drop a spoken "last four <digit words>" suffix before parsing words
    for i in range(len(toks) - 1):
        if toks[i] in ("last", "ending", "ends"):
            j = i + 1
            if j < len(toks) and toks[j] in ("four", "4", "char", "chaar", "४"):
                j += 1
            if j + 3 < len(toks) and all(toks[k] in DIGIT_WORDS for k in range(j, j + 4)):
                toks = toks[:i] + toks[j + 4:]
                break
    val = _word_amount(toks)
    if val and val > 0:
        return int(round(val * 100))
    return None


# --------------------------------------------------------------------------- #
# Ordinals (which transaction / which card)
# --------------------------------------------------------------------------- #

_ORDINALS = {
    1: ("first", "pehla", "pehle", "1st", "one", "पहला", "पहले", "पहली",
        "पहिला", "पहिले", "पहिली", "पहिल्या", "প্রথম", "প্রথমটি", "మొదటి"),
    2: ("second", "doosra", "dusra", "doosre", "2nd", "two", "दूसरा", "दूसरे", "दूसरी",
        "दुसरा", "दुसरे", "दुसरी", "दुसऱ्या", "দ্বিতীয়", "రెండవ", "రెండో"),
    3: ("third", "teesra", "tisra", "teesre", "3rd", "three", "तीसरा", "तीसरे", "तीसरी",
        "तिसरा", "तिसरे", "तिसरी", "तिसऱ्या", "তৃতীয়", "మూడవ", "మూడో"),
}


def extract_ordinal(text: str) -> int | None:
    """Earliest ordinal mentioned wins ('third one' -> 3, not 1)."""
    toks = tokens(text)
    best: tuple[int, int] | None = None
    for idx, keys in _ORDINALS.items():
        for k in keys:
            seq = tuple(tokens(k))
            if not seq:
                continue
            for pos in _has_seq(toks, seq):
                if best is None or pos < best[0]:
                    best = (pos, idx)
    return best[1] if best else None


# --------------------------------------------------------------------------- #
# Callback time slot
# --------------------------------------------------------------------------- #

_CALLBACK_SLOTS = {
    "morning": ("morning", "subah", "savere", "सुबह", "सवेरे", "காலை", "ఉదయం", "সকাল",
                "सकाळ"),
    "afternoon": ("afternoon", "dopahar", "दोपहर", "மதியம்", "మధ్యాహ్నం", "দুপুর",
                  "दुपार"),
    "evening": ("evening", "shaam", "sham", "शाम", "மாலை", "சாயங்காலம்", "సాయంత్రం",
                "সন্ধ্যা", "संध्याकाळ"),
}


def extract_callback_slot(text: str) -> str | None:
    toks = tokens(text)
    for slot, keys in _CALLBACK_SLOTS.items():
        for k in keys:
            if _has_seq(toks, tuple(tokens(k))):
                return slot
    return None


# --------------------------------------------------------------------------- #
# Mid-call language switch
# --------------------------------------------------------------------------- #

_LANGUAGE_WORDS = {
    "hinglish": ("hinglish",),
    "hi": ("hindi", "हिंदी", "हिन्दी", "हिंदी में", "हिन्दी में"),
    "en": ("english", "अंग्रेज़ी", "अंग्रेजी", "angrezi", "inglis", "ஆங்கிலம்", "ஆங்கிலத்தில்"),
    "ta": ("tamil", "தமிழ்", "தமிழில்"),
    "bn": ("bengali", "bangla", "বাংলা", "বাংলায়"),
    "mr": ("marathi", "मराठी", "मराठीत"),
    "te": ("telugu", "తెలుగు", "తెలుగులో"),
}


def extract_target_language(text: str) -> str | None:
    """Language the caller asks the agent to switch to ('speak in Hindi' -> 'hi')."""
    toks = tokens(text)
    for code, keys in _LANGUAGE_WORDS.items():
        for k in keys:
            if _has_seq(toks, tuple(tokens(k))):
                return code
    return None


_BIRTH_YEAR_RE = re.compile(r"(?<!\d)(19[3-9]\d|20[0-1]\d)(?!\d)")


def extract_birth_year(text: str) -> int | None:
    """A plausible birth year (1930-2019) used for step-up verification."""
    m = _BIRTH_YEAR_RE.search(normalise_digits(text))
    return int(m.group(1)) if m else None


# --------------------------------------------------------------------------- #
# Bundle
# --------------------------------------------------------------------------- #

def extract_slots(text: str) -> dict:
    """All action-driving slots found in one caller utterance."""
    out: dict = {}
    cid = extract_customer_id(text)
    if cid:
        out["customer_id"] = cid
    last4 = extract_last4(text)
    if last4:
        out["last4"] = last4
    # A verification utterance ("id ... last four ...") never carries an amount.
    amt = None if cid else extract_amount_paise(text)
    if amt:
        out["amount_paise"] = amt
    ordi = extract_ordinal(text)
    if ordi:
        out["ordinal"] = ordi
    slot = extract_callback_slot(text)
    if slot:
        out["callback_slot"] = slot
    target = extract_target_language(text)
    if target:
        out["target_language"] = target
    year = extract_birth_year(text)
    if year:
        out["birth_year"] = year
    return out
