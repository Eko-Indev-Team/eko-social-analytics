"""Language helpers for Chat with NADIA: Hindi (Devanagari), Hinglish and English questions.

Voice input in hi-IN arrives in Devanagari ("सबसे ज्यादा लीड किस कैंपेन से आई"), typed questions are usually Hinglish
("sabse zyada lead kis campaign se aayi") or English. ``normalize`` maps all three onto one Latin, lower-case form so
the intent rules only need Latin keywords; ``lang_of`` decides which language to answer in.
"""

from __future__ import annotations

import re
import unicodedata

DEVANAGARI = re.compile(r"[\u0900-\u097F]")

# Devanagari words (as speech recognition writes them) → the Latin keyword the intent rules use. Longest first wins.
DEVANAGARI_WORDS: dict[str, str] = {
    # nouns of the product
    "कैंपेन": "campaign", "कैम्पेन": "campaign", "कैंपेंस": "campaigns", "अभियान": "campaign",
    "लीड्स": "leads", "लीड": "lead", "लीडस": "leads",
    "विज्ञापन": "ad", "ऐड्स": "ads", "ऐड": "ad", "एड्स": "ads", "एड": "ad", "ऍड": "ad",
    "फेसबुक": "facebook", "फ़ेसबुक": "facebook", "इंस्टाग्राम": "instagram", "इंस्टा": "instagram",
    "पोस्ट्स": "posts", "पोस्ट": "post", "रील्स": "reels", "रील": "reel",
    "कैप्शन": "caption", "हेडलाइन": "headline", "टैगलाइन": "tagline", "कंटेंट": "content", "सामग्री": "content",
    "एजेंट्स": "agents", "एजेंट": "agent", "टेबल्स": "tables", "टेबल": "table", "तालिका": "table",
    "पेज": "page", "पेजेस": "pages", "बटन": "button", "सेटिंग्स": "settings", "सेटिंग": "settings",
    "रिपोर्ट": "report", "कमेंट्स": "comments", "कमेंट": "comment", "टिप्पणी": "comment",
    "खर्चा": "kharcha", "खर्च": "kharcha", "स्पेंड": "spend", "बजट": "budget", "पैसा": "paisa", "पैसे": "paisa",
    "क्लिक": "click", "क्लिक्स": "clicks", "सीटीआर": "ctr", "सीपीएल": "cpl",
    "फॉलोअर्स": "followers", "फॉलोवर्स": "followers", "रीच": "reach", "एंगेजमेंट": "engagement",
    # question words
    "सबसे": "sabse", "ज्यादा": "zyada", "ज़्यादा": "zyada", "अधिक": "zyada", "कम": "kam", "बेहतर": "behtar",
    "अच्छा": "accha", "अच्छी": "acchi", "बेस्ट": "best", "कौन": "kaun", "कौनसा": "kaunsa", "कौनसी": "kaunsi",
    "किस": "kis", "किसने": "kisne", "कितना": "kitna", "कितने": "kitne", "कितनी": "kitni", "क्या": "kya",
    "कहाँ": "kahan", "कहां": "kahan", "कैसे": "kaise", "क्यों": "kyon", "से": "se", "में": "mein", "पर": "par",
    "आई": "aayi", "आया": "aaya", "आए": "aaye", "आये": "aaye", "मिली": "mili", "मिले": "mile",
    "या": "ya", "और": "aur", "का": "ka", "की": "ki", "के": "ke", "है": "hai", "हैं": "hain",
    "करो": "karo", "कर": "kar", "दो": "do", "बंद": "band", "चालू": "chalu", "शुरू": "shuru", "रोको": "roko",
    "खोलो": "kholo", "खोल": "khol", "दिखाओ": "dikhao", "बताओ": "batao", "बता": "bata", "लिखो": "likho",
    "सुझाव": "sujhav", "नया": "naya", "नए": "naye", "नई": "nayi", "आज": "aaj", "कल": "kal", "हफ्ते": "hafte",
    "प्रदर्शन": "performance", "परफॉर्मेंस": "performance", "तुलना": "compare", "नमस्ते": "namaste", "हेलो": "hello",
    "हुआ": "hua", "हुई": "hui", "दिखा": "dikha", "धन्यवाद": "thanks", "शुक्रिया": "thanks", "मदद": "madad",
    "स्टेटस": "status", "लाइव": "live", "चल": "chal", "रहा": "raha", "रही": "rahi", "रहे": "rahe",
}

# Hindi / Hinglish markers (Latin) that make the answer Hinglish.
HINGLISH_MARKERS = frozenset(
    "sabse zyada jyada kam kaun kaunsa kaunsi kis kisne kitna kitne kitni kya kahan kaise kyon se mein par aayi aaya aaye mili "
    "mile hai hain karo band chalu shuru roko kholo dikhao batao bata likho sujhav naya naye nayi aaj kal kharcha paisa "
    "accha acchi behtar hafte madad hua hui dikha raha rahi rahe chal ya aur ka ki ke".split()
)


def strip_nukta(text: str) -> str:
    """ज़्यादा → ज्यादा, फ़ेसबुक → फेसबुक (speech engines differ on the dot below)."""
    decomposed = unicodedata.normalize("NFD", text)
    return unicodedata.normalize("NFC", decomposed.replace("\u093c", ""))


_DEV_PLAIN = {strip_nukta(k): v for k, v in DEVANAGARI_WORDS.items()}


def has_devanagari(text: str | None) -> bool:
    return bool(text and DEVANAGARI.search(text))


def transliterate(text: str) -> str:
    """Replace the known Devanagari words with their Latin keyword (unknown Devanagari is left as it is)."""
    if not has_devanagari(text):
        return text
    parts = re.split(r"([\s,.!?।॥\-/]+)", strip_nukta(text))
    return "".join(_DEV_PLAIN.get(p, _DEV_PLAIN.get(p.rstrip("ोंेांै"), p)) if has_devanagari(p) else p for p in parts)


def normalize(text: str | None) -> str:
    """Lower-case Latin form for matching: Devanagari keywords translated, punctuation dropped, spaces collapsed."""
    value = transliterate(text or "")
    value = value.lower().replace("’", "'")
    value = re.sub(r"[^\w\s:'.\-]", " ", value)
    value = re.sub(r"(?<![\w])[.\-]|[.\-](?![\w])", " ", value)
    return re.sub(r"\s+", " ", value).strip()


def words(text: str) -> set[str]:
    return set(text.split())


def lang_of(text: str | None) -> str:
    """'hi' for Devanagari, 'hinglish' for Latin Hindi, else 'en'."""
    if has_devanagari(text):
        return "hi"
    tokens = words(normalize(text))
    return "hinglish" if tokens & HINGLISH_MARKERS else "en"


def L(lang: str, en: str, hinglish: str | None = None, hi: str | None = None) -> str:
    """Pick the phrasing for the answer language (Hindi falls back to Hinglish, then English)."""
    if lang == "hi":
        return hi or hinglish or en
    if lang == "hinglish":
        return hinglish or en
    return en
