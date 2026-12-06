"""What a good store listing has. Each check reads the facts the store reports (omg-ops.php /ops/audit) and
returns a problem or nothing. Staff switch checks off and set the limits under Store health → Rules."""

from dataclasses import dataclass
from typing import Any

PHYSICAL = {"hardware", "accessory"}
SPEC_TYPES = {
    "game",
    "dlc",
}  # the Specifications block (publisher, developer, languages, genre) belongs to these

CHECKS: dict[str, tuple[str, str]] = {
    "specs": ("Specifications incomplete", "bad"),
    "no_image": ("No main image", "bad"),
    "no_price": ("No price", "bad"),
    "no_gallery": ("Too few gallery images", "warn"),
    "thin_description": ("Description too short", "warn"),
    "no_category": ("No category", "warn"),
    "no_platform": ("No platform", "warn"),
    "no_region": ("No region", "warn"),
    "no_seo": ("SEO title or description missing", "warn"),
    "missing_on_store": ("Published in the OS but not live on the store", "bad"),
}

DEFAULTS: dict[str, Any] = {
    "enabled": {k: True for k in CHECKS},
    "min_description": 150,
    "min_gallery": 1,
    "batch": 100,
}


@dataclass(frozen=True)
class Issue:
    check: str
    detail: str


def settings_from(value: dict[str, Any] | None) -> dict[str, Any]:
    cfg: dict[str, Any] = {**DEFAULTS, **(value or {})}
    cfg["enabled"] = {**DEFAULTS["enabled"], **((value or {}).get("enabled") or {})}
    return cfg


def evaluate(f: dict[str, Any], cfg: dict[str, Any]) -> list[Issue]:
    """Problems of one listing. A count of -1 means the store has no such attribute at all: not checked."""
    on = cfg["enabled"]
    out: list[Issue] = []
    typ = str(f.get("type") or "")
    physical = bool(f.get("physical")) or typ in PHYSICAL

    if on.get("specs") and not physical and (typ in SPEC_TYPES or typ == ""):
        missing = [
            label
            for key, label in (
                ("publishers", "Publisher"),
                ("developers", "Developer"),
                ("languages", "Languages"),
                ("genres", "Genre"),
            )
            if int(f.get(key, -1)) == 0
        ]
        if missing:
            out.append(Issue("specs", "Missing in the Specifications block: " + ", ".join(missing)))
    if on.get("no_image") and not f.get("has_image"):
        out.append(Issue("no_image", "The listing has no main image."))
    if on.get("no_price") and float(f.get("price") or 0) <= 0:
        out.append(Issue("no_price", "The price is 0 or empty."))
    if on.get("no_gallery") and int(f.get("gallery") or 0) < int(cfg["min_gallery"]):
        out.append(
            Issue(
                "no_gallery", f"{int(f.get('gallery') or 0)} gallery images, at least {cfg['min_gallery']}."
            )
        )
    if on.get("thin_description"):
        length = max(int(f.get("description_len") or 0), 0)
        if length < int(cfg["min_description"]):
            out.append(
                Issue(
                    "thin_description",
                    f"Description is {length} characters, at least {cfg['min_description']}.",
                )
            )
    if on.get("no_category") and not f.get("categories"):
        out.append(Issue("no_category", "The listing is in no category."))
    if not physical:
        if (
            on.get("no_platform")
            and int(f.get("platforms", -1)) == 0
            and typ in SPEC_TYPES | {"game_account"}
        ):
            out.append(Issue("no_platform", "No platform is set."))
        if on.get("no_region") and int(f.get("regions", -1)) == 0 and typ in SPEC_TYPES | {"game_account"}:
            out.append(Issue("no_region", "No region is set."))
    if on.get("no_seo") and not (f.get("seo_title") and f.get("seo_description")):
        missing_seo = [
            n for n, k in (("title", "seo_title"), ("description", "seo_description")) if not f.get(k)
        ]
        out.append(Issue("no_seo", "SEO " + " and ".join(missing_seo) + " missing."))
    return out
