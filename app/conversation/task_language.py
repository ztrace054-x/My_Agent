"""Bengali keyword hints for local task classification, not tool authorization."""
from unicodedata import normalize

from .tokenizer import contains_phrase


def fold_intent(text):
    return " ".join(normalize("NFC", text.casefold()).split())


BENGALI_HINTS = {
    "explicit tool": (
        "টুল ব্যবহার", "টুল চালাও", "ব্রাউজার ব্যবহার", "ক্যালকুলেটর চালাও",
    ),
    "external research": (
        "সর্বশেষ", "খুঁজে দেখো", "ওয়েবে খুঁজে দেখো", "অনলাইনে যাচাই", "ওয়েব সার্চ",
    ),
    "security analysis": (
        "নিরাপত্তা", "সিকিউরিটি", "দুর্বলতা", "থ্রেট মডেল", "হুমকি মডেল",
    ),
    "coding": (
        "কোড", "কোডটা", "কোডিং", "কম্পাইলার", "ইউনিট টেস্ট", "টেস্ট চালাও",
    ),
    "complex reasoning": (
        "তুলনা", "পরিকল্পনা", "বিশ্লেষণ", "ট্রেডঅফ",
    ),
    "debugging": (
        "ডিবাগ", "ডিবাগিং", "ত্রুটি", "ত্রুটিটা", "এরর", "এররটা", "ট্রেসব্যাক", "স্ট্যাক ট্রেস",
    ),
    "research": (
        "গবেষণা", "সাহিত্য পর্যালোচনা", "লিটারেচার রিভিউ",
    ),
    "multi-step": (
        "তারপর", "এরপর", "পরবর্তীতে",
    ),
    # These imperatives also qualify for the explicit coding-workflow rule.
    "coding action": (
        "কোড লেখো", "টেস্ট লেখো", "স্ক্রিপ্ট লেখো", "ফাংশন লেখো", "কোড রিফ্যাক্টর",
    ),
}
FOLDED_HINTS = {name: tuple(map(fold_intent, phrases)) for name, phrases in BENGALI_HINTS.items()}


def bengali_hints(text):
    if not any("\u0980" <= char <= "\u09ff" for char in text):
        return frozenset()
    folded = fold_intent(text)
    return frozenset(
        name for name, phrases in FOLDED_HINTS.items()
        if any(contains_phrase(folded, phrase) for phrase in phrases)
    )
