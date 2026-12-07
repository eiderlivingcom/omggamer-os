"""Titles for separate store listings (one per platform + edition + region + delivery type).

A listing is named from the game itself plus only its own options, never from AI-written copy, which describes
one version and would put its edition, region and platform on every page:
"Red Dead Redemption 2 Special Edition (United States) (Xbox One) - Xbox Live - Digital Key".
The device and store words match the store's own title rules (mu-plugin omg-titles.php).
"""

import re

from app.catalogue.normalize import face_values

_PC = (
    "steam",
    "epic games",
    "epic",
    "gog",
    "gog.com",
    "ea app",
    "origin",
    "ubisoft connect",
    "uplay",
    "ubisoft",
    "battle.net",
    "rockstar",
    "rockstar games",
    "rockstar games launcher",
    "pc",
    "windows",
    "microsoft store",
    "ms store",
    "ms store (pc)",
)
_DEVICES = {
    **{p: "PC" for p in _PC},
    "mac": "Mac",
    "xbox one": "Xbox One",
    "xbox series x|s": "Xbox Series X|S",
    "xbox series": "Xbox Series X|S",
    "xbox": "Xbox One / Xbox Series X|S",
    "xbox live": "Xbox One / Xbox Series X|S",
    "playstation 4": "PS4",
    "ps4": "PS4",
    "playstation 5": "PS5",
    "ps5": "PS5",
    "playstation": "PS4 / PS5",
    "psn": "PS4 / PS5",
    "playstation network": "PS4 / PS5",
    "nintendo switch": "Nintendo Switch",
    "switch": "Nintendo Switch",
    "nintendo": "Nintendo Switch",
    "nintendo switch 2": "Nintendo Switch 2",
}
_STORES = {
    "steam": "Steam",
    "epic games": "Epic Games",
    "epic": "Epic Games",
    "gog": "GOG",
    "gog.com": "GOG",
    "ea app": "EA App",
    "origin": "EA App",
    "ubisoft connect": "Ubisoft Connect",
    "uplay": "Ubisoft Connect",
    "ubisoft": "Ubisoft Connect",
    "battle.net": "Battle.net",
    "rockstar": "Rockstar",
    "rockstar games": "Rockstar",
    "rockstar games launcher": "Rockstar",
    "microsoft store": "Microsoft Store",
    "ms store": "Microsoft Store",
    "ms store (pc)": "Microsoft Store",
}
_NO_PLATFORM = {"", "other", "any"}
# An AI-style listing suffix: "(Global) (PC) - Rockstar Games - Digital Key ..."
_SUFFIX = re.compile(
    r"\s*\([^()]*\)\s*\((?:PC|Mac|Xbox[^()]*|PS[45][^()]*|Nintendo[^()]*|Android|iOS)\)\s*[-\u2013\u2014].*$"
)


def game_name(title: str) -> str:
    """The game's own name: any listing suffix someone put in the title is removed."""
    cleaned = _SUFFIX.sub("", title or "").strip()
    return cleaned or (title or "").strip()


_TOP_UP = re.compile(r"(?:\s*[-\u2013\u2014|:]\s*)?\b(?:top[\s-]?up)s?\b", re.IGNORECASE)


def no_top_up(title: str) -> str:
    """Titles never say "Top Up", whoever wrote them (AI, supplier or staff)."""
    cleaned = re.sub(r"\(\s*\)", "", _TOP_UP.sub("", title or ""))
    cleaned = re.sub(r"\s{2,}", " ", cleaned).strip(" -\u2013\u2014|:")
    return cleaned or (title or "")


def device(platform: str) -> str:
    p = (platform or "").strip()
    return "" if p.lower() in _NO_PLATFORM else _DEVICES.get(p.lower(), p)


def store(platform: str) -> str:
    p = (platform or "").strip().lower()
    if p in _NO_PLATFORM or p in ("pc", "windows", "mac"):
        return ""
    if p.startswith("xbox"):
        return "Xbox Live"
    if p.startswith(("playstation", "ps")):
        return "PSN"
    if "nintendo" in p or p == "switch":
        return "Nintendo eShop"
    return _STORES.get(p, (platform or "").strip())


def type_label(delivery: str, product_type: str) -> str:
    if delivery == "gift":
        return "Gift"
    if delivery == "account" or product_type == "game_account":
        return "Account"
    if delivery == "gift_card" or product_type == "gift_card":
        return "Gift Card"
    if product_type == "game_currency":
        return ""  # no "Top-up" wording in titles
    if product_type == "dlc":
        return "DLC Key"
    if product_type == "subscription":
        return "Subscription"
    return "Digital Key"


def with_amount(name: str, amounts: list[str], product_type: str = "gift_card") -> str:
    """A gift card or currency name that lacks its face value gets it from the supplier titles: only when
    they name exactly one value (several would be a guess)."""
    if len(amounts) != 1 or face_values([name], product_type):
        return name
    return f"{name} {amounts[0]}"


def listing_title(
    title: str,
    edition: str,
    region: str,
    platform: str,
    delivery: str,
    product_type: str,
    amounts: list[str] | None = None,
) -> str:
    """edition: "" for Standard (never written). amounts: face values found in the supplier titles."""
    name = game_name(title)
    if amounts and (product_type in ("gift_card", "game_currency") or delivery == "gift_card"):
        name = with_amount(name, amounts, product_type)
    if edition and edition.lower() not in name.lower():
        name = f"{name} {edition}"
    if region and region.lower() != "any":
        name = f"{name} ({region})"
    if product_type in ("hardware", "accessory"):
        return name
    if product_type == "game_currency":
        return name  # "Fortnite 1,000 V-Bucks (Global)": the amount is in the name, no device, store or type
    if product_type == "gift_card" or delivery == "gift_card":
        # "Steam Gift Card $20 (United States)": the brand is the platform; "Gift Card" is said once.
        return name if re.search(r"gift\s*card", name, re.IGNORECASE) else f"{name} - Gift Card"
    if product_type == "software":
        # "Microsoft Office 2021 Professional Plus (Global) - Digital Key": a device only for Mac.
        label = type_label(delivery, product_type)
        mac = f" ({device(platform)})" if device(platform) == "Mac" else ""
        return f"{name}{mac} - {label}"
    if device(platform):
        name = f"{name} ({device(platform)})"
    if store(platform):
        name = f"{name} - {store(platform)}"
    label = type_label(delivery, product_type)
    return f"{name} - {label}" if label else name
