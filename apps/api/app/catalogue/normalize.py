"""Text normalisation used to group supplier records into master products and variants.

Supplier titles carry the variant in the name ("Star Wars Outlaws Gold Edition (PS5) Digital Key (Global)").
`match_key` strips platform, region, edition and delivery words so every variant of the same game lands on one
master product. When a supplier provides a clean base name (Kinguin's `originalName`), that is preferred.
"""

import hashlib
import json
import re
import unicodedata
from typing import Any

_PLATFORM = (
    r"pc|mac|macos|linux|steam|steam deck|epic( games)?( store)?|gog( com)?|origin|ea app|ea play|uplay|"
    r"ubisoft connect|battle\.?net|rockstar( games)?( launcher)?|microsoft store|windows( 10| 11)?( store)?|"
    r"xbox( one| 360| series x\|s| series x| series s| series)?|xbox live|"
    r"ps ?[345]|playstation( [345])?( network)?|psn|nintendo( switch)?( eshop)?|switch|eshop|"
    r"android|ios|google play|app store"
)
_REGION = (
    r"global|worldwide|row|rest of (the )?world|eu|europe|emea|us|usa|na|north america|uk|united kingdom|"
    r"latam|asia|apac|oceania|au|australia|nz|ca|canada|in|india|tr|turkey|ru|russia|cis|br|brazil|mx|mexico|"
    r"de|germany|fr|france|pl|poland|jp|japan|cn|china|kr|korea|ar|argentina|za|south africa|me|middle east"
)
_DELIVERY = (
    r"cd ?key|key|digital( code| key| download)?|code|account|gift ?card|voucher|dlc|download|steam gift|gift"
)
_EDITION = (
    # Words that are always an edition marker on their own...
    r"(?:(?:standard|deluxe|gold|ultimate|premium|digital deluxe|super deluxe|game of the year|goty|"
    r"collector'?s)(?: edition| bundle| pack)?"
    # ...and words that can be part of a real title ("GTA V Enhanced", "Dark Souls Remastered") unless
    # followed by "Edition".
    r"|(?:complete|definitive|special|limited|enhanced|anniversary|legendary|founder'?s|launch|day one|"
    r"cross-gen|remastered)(?: edition| bundle| pack))"
)

_BRACKETS = re.compile(r"\(([^)]*)\)|\[([^\]]*)\]")
_WORDS = re.compile(rf"\b({_PLATFORM}|{_REGION}|{_DELIVERY})\b", re.IGNORECASE)
_EDITION_RE = re.compile(rf"\b{_EDITION}\b", re.IGNORECASE)
_SPACES = re.compile(r"\s+")
_PUNCT_EDGES = re.compile(r"^[\s:\-\u2013\u2014|,/+.]+|[\s:\-\u2013\u2014|,/+.]+$")


def fold(text: str) -> str:
    """Lower-case, strip accents and trademark signs, collapse spaces."""
    # Strip trademark signs before NFKD, which would turn "™" into "TM".
    t = (text or "").replace("™", "").replace("®", "").replace("©", "")
    t = unicodedata.normalize("NFKD", t)
    t = "".join(c for c in t if not unicodedata.combining(c))
    return _SPACES.sub(" ", t).strip().lower()


def base_title(title: str) -> str:
    """Human-readable title without platform, region, edition and delivery words."""
    t = _BRACKETS.sub(" ", title or "")
    t = _EDITION_RE.sub(" ", t)
    t = _WORDS.sub(" ", t)
    t = _SPACES.sub(" ", t)
    # Words like "Account" or "Key" can leave a dangling separator ("Outlaws -").
    t = _PUNCT_EDGES.sub("", t)
    return t.strip() or (title or "").strip()


def edition_of(title: str) -> str | None:
    """The edition named in a supplier title ("Gold Edition", "GOTY"): editions are separate variants."""
    m = _EDITION_RE.search(_BRACKETS.sub(" ", title or ""))
    if not m:
        return None
    words = m.group(0).strip()
    return words.upper() if words.lower() == "goty" else " ".join(w.capitalize() for w in words.split())


def match_key(title: str) -> str:
    """Grouping key: folded base title with punctuation removed."""
    k = fold(base_title(title))
    k = re.sub(r"[^a-z0-9 ]+", " ", k)
    return _SPACES.sub(" ", k).strip()[:300]


def slugify(text: str, max_len: int = 200) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", fold(text)).strip("-")
    return (s or "item")[:max_len].strip("-")


def variant_key(
    platform: str | None,
    edition: str | None,
    region: str | None,
    activation_type: str | None,
    language: str | None,
) -> str:
    """NULL-safe identity of a variant within one product."""
    return "|".join(fold(v) if v else "" for v in (platform, edition, region, activation_type, language))[
        :400
    ]


def payload_checksum(payload: dict[str, Any]) -> str:
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)
    return hashlib.sha256(raw.encode()).hexdigest()


# In-game currency ("game cash"): V-Bucks, Robux, FC Points, Apex Coins, PUBG UC, Free Fire diamonds,
# GTA Shark Cards... Named currencies match on their own; generic units (coins, points, gems...) only after
# an amount, so "Gold Edition" or "Cash Cleaner Simulator" are not caught. Wallet top-ups and store gift
# cards are not currency.
GAME_CURRENCY_NAMED = re.compile(
    r"\b(v-?bucks|robux|minecoins|primogems|genesis crystals|shark\s+(?:cash\s+)?card|virtual currency"
    r"|in-?game currency|game cash|gta\s?\$)",
    re.IGNORECASE,
)
GAME_CURRENCY_AMOUNT = re.compile(
    r"\b\d[\d,.]*\s*(?:k\s+)?(?:\+\s*\d[\d,.]*\s*)?(?:bonus\s+)?"
    r"(?:fc |fifa |apex |valorant |riot |cod |nba |vc |r6 |ultimate team |call of duty |g-)?"
    r"(?:points|coins|diamonds|gems|crystals|credits|uc|vp|rp|cp|tokens|crowns|platinum|shards|bucks|gold|silver|atoms)\b"
    r"(?!\s+(?:edition|pack\s+edition|ultimate))",
    re.IGNORECASE,
)


# A game sold together with currency ("GTA V & Great White Shark Card", "... + 500 Atoms") is the game.
# "600 + 60 UC" is a pack with a bonus: a number before the plus does not count.
_WITH_CURRENCY = re.compile(
    r"(?<!\d)(?<!\d\s)(?:&|\+)\s*(?:[\w'$.,]+\s+){0,4}?"
    r"(?:shark\s+(?:cash\s+)?card|gold bars|atoms|coins|points)\b",
    re.IGNORECASE,
)


def is_game_with_currency(title: str) -> bool:
    return bool(_WITH_CURRENCY.search(title or ""))


def is_game_currency(title: str) -> bool:
    t = title or ""
    if _WITH_CURRENCY.search(t):
        return False
    if GAME_CURRENCY_NAMED.search(t):
        return True
    # Under 10 the number belongs to the game's name ("Red Dead Redemption 2 Gold"), not to an amount.
    return any(
        int(re.sub(r"\D", "", re.match(r"\d[\d,.]*", m.group(0)).group(0))) >= 10  # type: ignore[union-attr]
        for m in GAME_CURRENCY_AMOUNT.finditer(t)
    )


# A gift card's face value as the supplier writes it: "$20", "A$50", "₺250", "20 EUR", "CAD 5".
_CODES = (
    "EUR|USD|GBP|CAD|AUD|NZD|TRY|TL|PLN|BRL|INR|JPY|CHF|SEK|NOK|DKK|AED|SAR|MXN|ARS|CLP|ZAR|RUB|SGD|MYR|PHP|THB"
    "|KRW|BGN|CNY|ILS|IQD|RON|HKD|TWD|IDR|VND|HUF|CZK|COP|PEN|KZT|UAH|EGP|KWD|QAR|OMR|BHD|JOD|NGN|PKR|UYU"
)
_SIGN = r"(?:(?:NZD|NZ|AUD|AU|A|CA|C|HK|SG|S|US|R)?\$|Rp(?=\d)|R(?=\d{2,}\s+ZA\b)|[£€₺₹¥₽₩₱฿₫])"
_NUMBER = r"\d[\d,]*(?:\.\d+)?"
_AMOUNT = re.compile(
    rf"(?<![\w.])(?:{_SIGN}\s?{_NUMBER}"
    rf"|(?:{_CODES})\s?{_NUMBER}(?!\w)"
    rf"|{_NUMBER}\s?(?:(?:{_CODES}|\u0440\u0443\u0431)\b|[$€₺₹¥₽₩₱฿₫](?!\w)))",
    re.IGNORECASE,
)
# A subscription card delivers time instead of money: "12 Months", "12-Month".
_DURATION = re.compile(r"(?<![\w.])(\d{1,3})[\s-]*(day|week|month|year)s?\b", re.IGNORECASE)
# A currency pack's size: "1720 Coins", "1,000 V-Bucks", "5000 (+700 Bonus) Coins".
_PACK = re.compile(
    r"(?<![\w.])(\d[\d,]*)\s*(?:\(\s*\+\s*[\d,]+\s*bonus\s*\)\s*)?"
    r"(?:(?:fc|fifa|apex|valorant|riot|cod|nba|call of duty|ultimate team)\s+)?"
    r"(v-?bucks|robux|minecoins|g-coins|gold bars|points|coins|diamonds|gems|crystals|credits|uc|vp|rp|cp|vc"
    r"|tokens|crowns|platinum|shards|bucks|gold|silver|atoms|virtual currency)\b",
    re.IGNORECASE,
)


def denominations(titles: list[str]) -> list[str]:
    """The face values named in supplier titles, in order, without repeats ("£15", "20 EUR")."""
    out: list[str] = []
    for t in titles:
        for m in _AMOUNT.finditer(t or ""):
            v = _SPACES.sub(" ", m.group(0)).strip()
            v = v.upper() if v[0].isalnum() else v
            if v not in out:
                out.append(v)
    return out


def pack_sizes(titles: list[str]) -> list[str]:
    """Currency amounts named in supplier titles ("1720 Coins"). Numbers under 10 are sequel numbers in
    game names ("Sudden Strike 2 Gold"), never a pack."""
    out: list[str] = []
    for t in titles:
        for m in _PACK.finditer(t or ""):
            number = int(m.group(1).replace(",", ""))
            if number < 10:
                continue
            unit = m.group(2).lower()
            unit = (
                "V-Bucks"
                if unit in ("vbucks", "v-bucks")
                else unit.upper()
                if unit in ("uc", "vp", "rp", "cp", "vc")
                else unit.title()
            )
            v = f"{number} {unit}"
            if v not in out:
                out.append(v)
    return out


def durations(titles: list[str]) -> list[str]:
    out: list[str] = []
    for t in titles:
        for m in _DURATION.finditer(t or ""):
            n = int(m.group(1))
            v = f"{n} {m.group(2).title()}{'' if n == 1 else 's'}"
            if v not in out:
                out.append(v)
    return out


def face_values(titles: list[str], product_type: str) -> list[str]:
    """What a gift card or currency pack delivers, as the supplier titles say it."""
    out: list[str] = []
    for t in titles:
        # Per title: a pack size first for currency, else money ("$1,500,000 Cash Card"), else a duration.
        found = (pack_sizes([t]) if product_type == "game_currency" else []) or denominations([t])
        if not found and product_type == "gift_card":
            found = durations([t])
        out += [v for v in found if v not in out]
    return out


# Words that say a record is money or credit even when no amount can be read from it.
_CREDIT_WORDS = re.compile(
    r"\b(card|ecard|prepaid|voucher|top[\s-]?up|points|coins|diamonds|gems|crystals|credits|tokens|uc|vp|rp)\b",
    re.IGNORECASE,
)


def looks_like_currency(title: str) -> bool:
    """Cautious: used to decide that a record is NOT a game."""
    if is_game_with_currency(title):
        return False
    return bool(
        is_game_currency(title) or face_values([title], "game_currency") or _CREDIT_WORDS.search(title or "")
    )


def record_values(title: str, description: str | None, product_type: str) -> list[str]:
    """What one supplier record delivers. The title says it; otherwise the description, but only when it names
    exactly one value. Lengths of time in a description ("valid for 12 months") are not an amount."""
    found = face_values([title], product_type)
    if found or not description:
        return found
    pack = pack_sizes([description]) if product_type == "game_currency" else []
    told = pack or denominations([description])
    return told if len(told) == 1 else []


def shared_value(
    titles: list[str], product_type: str, descriptions: list[str | None] | None = None
) -> list[str]:
    """The one value every record names, as a list of one; empty when any record names none or another."""
    told = descriptions or [None] * len(titles)
    found = [record_values(t, d, product_type) for t, d in zip(titles, told, strict=True)]
    if not found or any(len(f) != 1 or f != found[0] for f in found):
        return []
    return found[0]
