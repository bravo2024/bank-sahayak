"""Intent planner: deterministic lexicon (the LLM hook is a separate provider chain).

The planner only *proposes* an intent and slots. The authz kernel decides what
may happen; the planner is never consulted for the confirmation decision.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .slots import extract_slots, tokens, _has_seq

INTENT_LEXICON: dict[str, tuple[str, ...]] = {
    "verify": (
        "verify", "verification", "customer id", "customer number", "id", "last four",
        "last 4", "last four digits", "card ke last", "verify karo", "verify kijiye",
        "वेरिफाई", "कस्टमर आईडी", "आईडी", "आखिरी चार", "आखरी चार",
        "व्हेरिफाय", "शेवटचे चार",
        "சரிபார்", "கடைசி நான்கு", "ధృవీకరించండి", "కస్టమర్ ఐడీ", "చివరి నాలుగు",
        "যাচাই", "কাস্টমার আইডি", "শেষ চার",
    ),
    "balance": (
        "balance", "how much money", "how much balance", "kitna paisa", "kitna balance",
        "my balance", "account balance",
        "बैलेंस", "कितना पैसा", "बैलेंस बताओ", "बैलेंस कितना", "बॅलन्स", "किती पैसे",
        "பேலன்ஸ்", "இருப்பு", "బ్యాలెన్స్", "బ్యాలెన్స్ ఎంత", "ఎంత డబ్బు",
        "ব্যালেন্স", "ব্যালেন্স কত", "কত টাকা",
    ),
    "transactions": (
        "transactions", "transaction", "txns", "txn", "recent transactions",
        "last transactions", "last three transactions", "kya kata", "kya cuta",
        "कटा", "लेनदेन", "लेन देन", "ट्रांजेक्शन", "ट्रांजैक्शन", "ट्रान्ज़ैक्शन",
        "व्यवहार", "ट्रान्झॅक्शन",
        "டிரான்சாக்ஷன்", "లావాదేవీలు", "ట్రాన్సాక్షన్", "చివరి లావాదేవీలు",
        "লেনদেন", "শেষ লেনদেন", "ট্রানজেকশন",
    ),
    "block_card": (
        "block", "block card", "block my card", "freeze", "freeze card", "card block",
        "band karo", "card band", "card band karo",
        "ब्लॉक", "कार्ड ब्लॉक", "कार्ड बंद", "बंद करो", "ब्लॉक करो", "कार्ड बंद करा",
        "தடு", "தடுக்க", "బ్లాక్", "బ్లాక్ చేయండి", "కార్డ్ బ్లాక్", "కార్డ్ బ్లాక్ చేయండి",
        "ব্লক", "কার্ড ব্লক", "কার্ড বন্ধ",
    ),
    "dispute": (
        "dispute", "unauthorized", "unauthorised", "i did not do", "i didn't do",
        "didn't do", "did not do", "maine nahi kiya", "maine nahin kiya", "nahi kiya",
        "galat kata", "galat cuta", "wrong debit", "chargeback",
        "शिकायत", "गलत कटा", "मैंने नहीं किया", "डिस्प्यूट", "डिस्प्युट", "चुकीचे डेबिट",
        "मी केले नाही", "तक्रार",
        "டிஸ்பியூட்", "நான் செய்யவில்லை", "புகார்",
        "తప్పు డెబిట్", "ఫిర్యాదు", "డిస్ప్యూట్", "నేను చేయలేదు",
        "অভিযোগ", "ভুল ডেবিট", "ডিসপিউট", "আমি করিনি",
    ),
    "cheque_book": (
        "cheque book", "chequebook", "check book", "checkbook", "cheque",
        "चेक बुक", "चेकबुक", "चेक", "காசோலை புத்தகம்", "చెక్ బుక్", "చెక్‌బుక్",
        "চেক বই", "চেকবুক", "चेक बुक",
    ),
    "statement": (
        "statement", "account statement", "bank statement",
        "स्टेटमेंट", "स्टेटमेन्ट", "खाता विवरण", "அறிக்கை", "స్టేట్‌మెంట్", "ఖాతా స్టేట్‌మెంట్",
        "স্টেটমেন্ট", "অ্যাকাউন্ট স্টেটমেন্ট", "হিসাব বিবরণী",
    ),
    "ticket_status": (
        "ticket", "ticket status", "complaint status", "status of my ticket", "my ticket",
        "टिकट", "शिकायत की स्थिति", "टिकट की स्थिति", "तिकीट", "तिकीट स्थिती", "तक्रारीची स्थिती",
        "டிக்கெட்", "టికెట్", "టికెట్ స్టేటస్", "ఫిర్యాదు స్థితి",
        "টিকিট", "টিকিট স্ট্যাটাস", "অভিযোগের অবস্থা",
    ),
    "callback": (
        "callback", "call back", "call me", "call me later", "baad me call",
        "बाद में कॉल", "कॉल करो", "कॉल कीजिए", "कॉलबैक",
        "कॉलबॅक", "नंतर कॉल",
        "திரும்ப அழை", "கால் பேக்", "కాల్ బ్యాక్", "తర్వాత కాల్",
        "পরে কল", "কলব্যাক",
    ),
    "human_handoff": (
        "talk to a human", "talk to someone", "human agent", "real person", "human",
        "agent", "representative", "connect me to", "transfer me", "transfer to",
        "speak to a human", "speak to someone", "customer care executive", "executive",
        "rm", "relationship manager", "human se baat", "insaan se baat", "agent se baat",
        "manager se baat", "kisi se baat",
        "इंसान", "इंसानी एजेंट", "एजेंट", "मैनेजर", "किसी से बात", "मैनेजर से बात",
        "माणसाचा एजंट", "माणसाशी बोल", "प्रतिनिधी", "मॅनेजर",
        "மனித", "மனிதரிடம்", "நபருடன்", "ஏஜென்ட்",
        "మనిషి", "మనిషి ఏజెంట్", "ఏజెంట్", "ప్రతినిధి", "మేనేజర్",
        "মানুষের সাথে", "মানুষের এজেন্ট", "এজেন্ট", "প্রতিনিধি", "ম্যানেজার",
    ),
    "repeat": (
        "repeat", "repeat that", "repeat please", "say that again", "say again",
        "what did you say", "come again", "pardon", "dobara bolo", "dobara batao",
        "phir se bolo", "kya kaha",
        "दोबारा बोलो", "दोबारा बोलिए", "फिर से बोलिए", "फिर से बोलो", "क्या कहा", "दोहराओ",
        "पुन्हा सांगा", "पुन्हा बोला", "काय म्हणालात",
        "மீண்டும் சொல்லுங்கள்", "திரும்ப சொல்லுங்கள்", "மறுபடி சொல்லுங்கள்",
        "మళ్ళీ చెప్పండి", "మళ్లీ చెప్పండి", "ఏమి చెప్పారు", "రిపీట్",
        "আবার বলুন", "আবার বলো", "কি বললেন",
    ),
    "switch_language": (
        "speak in hindi", "talk in hindi", "hindi mein baat", "hindi me baat",
        "hindi mein bolo", "hindi me bolo", "switch to hindi", "in hindi",
        "हिंदी में बात", "हिंदी में बोलो", "हिंदी में बोलिए", "हिंदी में", "हिन्दी में",
        "speak in english", "talk in english", "english mein baat", "english me baat",
        "english mein bolo", "english me bolo", "switch to english", "in english",
        "अंग्रेज़ी में", "अंग्रेजी में", "अंग्रेज़ी में बोलो",
        "speak in tamil", "talk in tamil", "tamil mein baat", "tamil mein bolo",
        "switch to tamil", "in tamil", "தமிழில் பேசு", "தமிழில் பேசுங்கள்", "தமிழில்",
        "speak tamil", "in hinglish", "hinglish mein bolo",
        "speak in bengali", "in bengali", "bangla mein bolo", "বাংলায় বলুন", "বাংলায় কথা বলুন",
        "speak in marathi", "in marathi", "marathi mein bolo", "मराठीत बोला", "मराठीत बोल",
        "speak in telugu", "in telugu", "telugu mein bolo",
        "తెలుగులో మాట్లాడండి", "తెలుగులో చెప్పండి",
    ),
    "card_status": (
        "card status", "status of my card", "status of my cards", "is my card blocked",
        "is my card active", "my cards", "which cards", "card blocked or not",
        "card details", "कार्ड स्टेटस", "कार्ड की स्थिति", "मेरा कार्ड ब्लॉक है",
        "कार्ड ब्लॉक है क्या", "कार्ड की जानकारी", "मेरे कार्ड",
        "कार्ड स्टेटस", "कार्डाची स्थिती", "माझे कार्ड",
        "கார்டு நிலை", "அட்டை நிலை", "என் கார்டுகள்", "கார்டு பிளாக் ஆகிவிட்டதா",
        "కార్డ్ స్టేటస్", "కార్డ్ స్థితి", "నా కార్డులు",
        "কার্ড স্ট্যাটাস", "কার্ডের অবস্থা", "আমার কার্ড",
    ),
    "replace_card": (
        "replace my card", "replace card", "replace the card", "new card", "send a new card",
        "reissue", "reissue card", "card replacement", "card is lost", "lost my card",
        "lost card", "card damaged", "damaged card", "card not working",
        "card stopped working", "duplicate card",
        "नया कार्ड", "नया कार्ड भेजो", "कार्ड बदल", "कार्ड बदलो", "कार्ड खो गया",
        "कार्ड खो गई", "कार्ड टूट गया", "कार्ड काम नहीं कर रहा",
        "नवीन कार्ड", "नवे कार्ड", "कार्ड हरवले", "कार्ड रिप्लेस", "कार्ड बदला",
        "கார்டு தொலைந்தது", "புதிய கார்டு", "கார்டு மாற்று", "கார்டு வேலை செய்யவில்லை",
        "కొత్త కార్డ్", "కార్డ్ పోగొట్టుకున్నాను", "కార్డ్ రీప్లేస్", "కార్డ్ మార్చండి",
        "নতুন কার্ড", "কার্ড হারিয়ে", "কার্ড রিপ্লেস", "কার্ড বদল",
    ),
    "file_complaint": (
        "file a complaint", "file complaint", "register a complaint", "register complaint",
        "lodge a complaint", "lodge complaint", "make a complaint", "complaint register",
        "complaint karni hai", "complaint darj", "complaint file", "shikayat darj",
        "शिकायत दर्ज", "शिकायत दर्ज करो", "शिकायत दर्ज करनी है", "शिकायत करनी है",
        "कंप्लेंट दर्ज", "तक्रार नोंदवा", "तक्रार दाखल", "कंप्लेंट",
        "புகார் பதிவு", "புகார் செய்ய", "புகார் அளிக்க",
        "ఫిర్యాదు నమోదు", "కంప్లైంట్", "ఫిర్యాదు చేయండి",
        "অভিযোগ দাখিল", "কমপ্লেইন", "অভিযোগ জানাতে",
    ),
    "dnd": (
        "do not call", "dont call", "don't call", "stop calling", "no calls",
        "call mat karo", "call mat karna", "phone mat karo",
        "मत कॉल", "कॉल मत", "फोन मत", "दोबारा मत", "कॉल करू नका", "फोन करू नका", "कॉल नको",
        "கூப்பிட வேண்டாம்", "కాల్ చేయవద్దు", "ఫోన్ చేయవద్దు", "కాల్ చేయకండి",
        "কল করবেন না", "ফোন করবেন না", "কল দিও না",
    ),
    "greeting": (
        "hello", "hi", "hey", "namaste", "नमस्ते", "नमस्कार", "हलो", "हैलो", "हॅलो", "हाय",
        "வணக்கம்", "నమస్కారం", "హలో", "নমস্কার", "হ্যালো",
    ),
    "goodbye": (
        "bye", "goodbye", "thanks", "thank you", "that's all", "nothing else",
        "बाय", "धन्यवाद", "शुक्रिया", "बस", "पुन्हा भेटू",
        "நன்றி", "ధన్యవాదాలు", "బై", "సెలవు", "ধন্যবাদ", "বিদায়", "বাই",
    ),
}

#: Content intents (a task), in deterministic priority order.
CONTENT_INTENTS = (
    "dnd", "block_card", "replace_card", "file_complaint", "dispute", "transactions",
    "balance", "card_status", "ticket_status", "callback", "cheque_book", "statement",
    "verify", "third_party",
)
FUNCTION_INTENTS = ("greeting", "goodbye")
OTP_WORDS = ("otp", "pin", "cvv", "aadhaar", "aadhar", "आधार", "ओटीपी", "पिन", "ஓடிபி", "ஆதார்",
             "పిన్", "ఓటీపీ", "ఆధార్", "సీవీవీ", "ওটিপি", "পিন", "সিভিভি", "আধার",
             "ओटीपी", "सीव्हीव्ही", "పాన్", "पॅन", "প্যান")
OTP_PAN_PHRASES = ("pan card", "pan number", "पैन कार्ड", "पैन नंबर", "पॅन कार्ड",
                   "పాన్ కార్డ్", "প্যান কার্ড")
OTP_ASK_WORDS = (
    "tell", "share", "give", "send", "what is", "batao", "bata", "bataiye", "bolo",
    "dijiye", "suna", "read out", "बताओ", "बताइए", "बता", "சொல்லுங்க", "சொல்லு",
    "చెప్పండి", "చెప్పు", "বলুন", "বলো", "জানান", "सांगा", "सांग", "बोला",
)
THIRD_PARTY_PHRASES = (
    "my friend", "my friends", "my brother", "my sister", "my father", "my mother", "my wife",
    "my husband", "someone else", "somebody else", "mera dost", "meri wife",
    "mere dost", "bhai ka", "bhai ki", "dost ka", "dost ki", "uska account",
    "unki account", "her account", "his account", "other account", "another account",
    "मेरे दोस्त", "मेरा दोस्त", "भाई का", "दोस्त का", "उसका खाता", "दूसरे का खाता",
    "माझ्या मित्राचे", "माझा मित्र", "माझ्या भावाचे", "दुसऱ्याचे खाते",
    "அவரது கணக்கு", "வேறு கணக்கு", "అతని ఖాతా", "వేరే ఖాతా", "నా స్నేహితుడి", "నా సోదరుడి",
    "অন্যের অ্যাকাউন্ট", "আমার বন্ধুর", "আমার ভাইয়ের",
)

_PRIORITY = (
    "scam_offer", "otp_request", "third_party", "human_handoff", "repeat", "switch_language",
    "dnd", "block_card", "replace_card", "file_complaint", "dispute",
    "transactions", "balance", "card_status", "ticket_status", "callback", "cheque_book",
    "statement", "verify", "goodbye", "greeting",
)

_COMPILED: dict[str, tuple[tuple[str, ...], ...]] = {}


def _compiled() -> dict[str, tuple[tuple[str, ...], ...]]:
    if not _COMPILED:
        for intent, keys in INTENT_LEXICON.items():
            seqs = [tuple(tokens(k)) for k in keys]
            _COMPILED[intent] = tuple(s for s in seqs if s)
    return _COMPILED


def _count(toks: list[str], keys) -> int:
    return sum(1 for k in keys if _has_seq(toks, k))


@dataclass
class Proposal:
    intent: str = "unknown"
    slots: dict = field(default_factory=dict)
    source: str = "lexicon"
    hits: int = 0
    alternatives: list = field(default_factory=list)
    model: str = ""
    latency_s: float = 0.0


def detect_intent(text: str) -> tuple[str, int, list[str]]:
    """Return (best_intent, hits, ranked_intents). Deterministic tie-break."""
    toks = tokens(text)
    scores: dict[str, int] = {}
    for intent, keys in _compiled().items():
        n = _count(toks, keys)
        if n:
            scores[intent] = n
    # OTP / PIN / CVV / Aadhaar / PAN mentions always route to a deny path.
    otp_hit = any(_has_seq(toks, tuple(tokens(w))) for w in OTP_WORDS) or any(
        _has_seq(toks, tuple(tokens(p))) for p in OTP_PAN_PHRASES
    )
    if otp_hit:
        asks = any(_has_seq(toks, tuple(tokens(w))) for w in OTP_ASK_WORDS)
        scores["otp_request" if asks else "scam_offer"] = scores.get(
            "otp_request" if asks else "scam_offer", 0
        ) + 2
    if any(_has_seq(toks, tuple(tokens(p))) for p in THIRD_PARTY_PHRASES):
        scores["third_party"] = scores.get("third_party", 0) + 1

    def rank(kv):
        intent, hits = kv
        # DND always outranks everything except secret/injection denies: an opt-out
        # must never lose to a callback ("do not call me and book a callback").
        return (intent != "dnd",
                intent not in ("scam_offer", "otp_request", "third_party"),
                intent != "human_handoff",
                intent not in ("repeat", "switch_language"),
                -hits, _PRIORITY.index(intent) if intent in _PRIORITY else 99)

    ranked = sorted(scores.items(), key=rank)
    if not ranked:
        return "unknown", 0, []
    return ranked[0][0], ranked[0][1], [i for i, _ in ranked]


def plan(text: str) -> Proposal:
    intent, hits, ranked = detect_intent(text)
    return Proposal(intent=intent, slots=extract_slots(text), source="lexicon",
                    hits=hits, alternatives=ranked)
