"""What the AI is given (facts), what it must return (schema) and how its answer is checked."""

import html
import re
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai import markup
from app.catalogue.normalize import face_values, fold, payload_checksum
from app.db.models import Product, ProductCategory, ProductMedia, ProductVariant, SupplierProduct

MAX_DESCRIPTION = 6000

OUTPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": [
        "title",
        "short_description",
        "long_description",
        "meta_title",
        "meta_description",
        "tags",
        "suggested_category",
        "image_alt_text",
        "missing_information",
        "focus_keyword",
        "edition_includes",
        "activation_steps",
        "system_requirements",
        "region_warning",
        "delivery_note",
        "product_pills",
        "metacritic_score",
        "faq",
    ],
    "properties": {
        "title": {"type": "string", "description": "SEO-friendly product title"},
        "short_description": {"type": "string", "description": "One or two sentences"},
        "long_description": {
            "type": "string",
            "description": "Markdown: ## section headings, ### subsections, short paragraphs, - lists",
        },
        "meta_title": {"type": "string"},
        "meta_description": {"type": "string"},
        "tags": {"type": "array", "items": {"type": "string"}},
        "suggested_category": {"type": ["string", "null"]},
        "image_alt_text": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["url", "alt"],
                "properties": {
                    "url": {"type": "string"},
                    "alt": {
                        "type": "string",
                        "description": (
                            "SEO alt text, also the image's file name on the store: game name, edition "
                            "or year if known, platform and what the image shows, 5 to 12 words, e.g. "
                            "'American Truck Simulator 2026 PC Steam key cover art'. "
                            "No file extensions or symbols."
                        ),
                    },
                },
            },
        },
        "missing_information": {"type": "array", "items": {"type": "string"}},
        # Store page sections and the Rank Math focus keyword (see the field prompts in AI Studio > Prompts).
        "focus_keyword": {"type": "string"},
        "edition_includes": {"type": "array", "items": {"type": "string"}},
        "activation_steps": {"type": "array", "items": {"type": "string"}},
        "system_requirements": {"type": "array", "items": {"type": "string"}},
        "region_warning": {"type": "string"},
        "delivery_note": {"type": "string"},
        "product_pills": {"type": "array", "items": {"type": "string"}},
        "metacritic_score": {"type": "string"},
        # FAQ tab on the product page (and FAQPage structured data).
        "faq": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["question", "answer"],
                "properties": {"question": {"type": "string"}, "answer": {"type": "string"}},
            },
        },
    },
}

FAQ_MAX_ITEMS, FAQ_MAX_QUESTION, FAQ_MAX_ANSWER = 10, 200, 900


def schema_for(field_prompts: dict[str, str]) -> dict[str, Any]:
    """The answer schema with each field's prompt (AI Studio > Prompts) as that field's description, so the
    model reads the instruction right where it writes the field."""
    import copy

    schema = copy.deepcopy(OUTPUT_SCHEMA)
    props = schema["properties"]
    for key, prompt in field_prompts.items():
        if not prompt or key not in props:
            continue
        if key == "image_alt_text":
            props[key]["items"]["properties"]["alt"]["description"] = prompt
        else:
            props[key]["description"] = prompt
    return schema


# Store page sections kept in product_content.sections: key -> (kind, max items, max characters per item).
SECTIONS: dict[str, tuple[str, int, int]] = {
    "edition_includes": ("list", 12, 200),
    "activation_steps": ("list", 10, 300),
    "system_requirements": ("list", 40, 200),
    "product_pills": ("list", 3, 30),
    "region_warning": ("text", 1, 400),
    "delivery_note": ("text", 1, 80),
    "metacritic_score": ("text", 1, 3),
}


def plain_text(value: str | None) -> str:
    if not value:
        return ""
    text = re.sub(r"(?i)<br\s*/?>|</p>|</li>|</h\d>", "\n", value)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    text = re.sub(r"[ \t]+", " ", text)
    return re.sub(r"\n\s*\n+", "\n\n", text).strip()


def _uniq(values: list[Any]) -> list[str]:
    out: list[str] = []
    for v in values:
        s = str(v).strip() if v is not None else ""
        if s and s not in out:
            out.append(s)
    return out


async def gather(
    db: AsyncSession, product: Product, only: set[uuid.UUID] | None = None
) -> tuple[dict[str, Any], str, list[str]]:
    """Facts for the prompt, the supplier description and the image URLs. Prices are deliberately left out.
    only: the variants of one store listing, so its facts (platform, edition, region...) are its own."""
    variants = list(
        (await db.execute(select(ProductVariant).where(ProductVariant.product_id == product.id))).scalars()
    )
    if only is not None:
        variants = [v for v in variants if v.id in only]
    sps = list(
        (
            await db.execute(
                select(SupplierProduct)
                .where(SupplierProduct.product_id == product.id)
                .order_by(SupplierProduct.created_at)
            )
        ).scalars()
    )
    if only is not None:
        sps = [sp for sp in sps if sp.variant_id in only] or sps
    media = list(
        (
            await db.execute(
                select(ProductMedia)
                .where(
                    ProductMedia.product_id == product.id,
                    ProductMedia.media_type.in_(("cover", "screenshot")),
                )
                .order_by(ProductMedia.media_type != "cover", ProductMedia.position)
                .limit(6)
            )
        ).scalars()
    )
    raw = [sp.raw_payload or {} for sp in sps]
    languages = _uniq(
        [lang for v in variants for lang in (v.variant_attributes or {}).get("languages") or []]
    )
    languages += [
        x for x in _uniq([lang for r in raw for lang in (r.get("languages") or [])]) if x not in languages
    ]
    genres = _uniq([g for r in raw for g in (r.get("genres") or [])])
    requirements = next((r.get("systemRequirements") for r in raw if r.get("systemRequirements")), None)
    facts: dict[str, Any] = {
        "product_name": product.canonical_title,
        "supplier_titles": _uniq([sp.original_title for sp in sps])[:10],
        "product_type": product.product_type,
        "platforms": _uniq([v.platform for v in variants]),
        "editions": _uniq([v.edition for v in variants]) or ["Standard"],
        "regions": _uniq([v.region for v in variants]),
        "activation": _uniq([v.activation_type for v in variants]),
        "languages": languages or ["English"],  # suppliers often send none: keys play in English
        "genres": genres,
        "developer": product.developer,
        "publisher": product.publisher,
        "release_date": product.release_date.isoformat() if product.release_date else None,
        "age_rating": next((r.get("ageRating") for r in raw if r.get("ageRating")), None),
        "system_requirements": requirements,
        "image_urls": [m.source_url for m in media],
    }
    if product.product_type in ("gift_card", "game_currency"):
        values = face_values([sp.original_title for sp in sps], product.product_type)
        if values:  # the amount the buyer receives; absent for other products so their hash is unchanged
            facts["face_values"] = values
    description = ""
    for sp in sps:
        description = plain_text(sp.original_description)
        if description:
            break
    return facts, description[:MAX_DESCRIPTION], [m.source_url for m in media]


def source_hash(facts: dict[str, Any], description: str) -> str:
    return payload_checksum({"facts": facts, "description": description})


async def category_names(db: AsyncSession) -> list[str]:
    return list((await db.execute(select(ProductCategory.name).order_by(ProductCategory.name))).scalars())


# ------------------------------------------------------------------ fact check

PLATFORM_TERMS = {
    "Steam": ["steam"],
    "PlayStation": ["playstation", "ps4", "ps5", "psn"],
    "Xbox": ["xbox"],
    "Nintendo": ["nintendo", "switch"],
    "Epic Games": ["epic games"],
    "GOG": ["gog"],
    "EA App": ["ea app", "origin"],
    "Ubisoft Connect": ["ubisoft connect", "uplay"],
    "Battle.net": ["battle.net", "battlenet"],
    "Rockstar": ["rockstar games launcher", "rockstar launcher"],
    "macOS": ["macos", "mac os"],
    "Linux": ["linux"],
    "Android": ["android"],
    "iOS": ["ios", "iphone", "ipad"],
}
EDITION_TERMS = [
    "deluxe",
    "gold edition",
    "ultimate",
    "premium edition",
    "complete edition",
    "definitive",
    "goty",
    "game of the year",
    "collector",
    "season pass",
    "legendary edition",
]
REGION_TERMS = [
    "europe",
    "worldwide",
    "global",
    "region free",
    "north america",
    "united states",
    "united kingdom",
    "asia",
    "latin america",
    "rest of the world",
    "russia",
    "turkey",
    "india",
    "australia",
]
LANGUAGE_TERMS = [
    "english",
    "german",
    "french",
    "spanish",
    "italian",
    "polish",
    "russian",
    "japanese",
    "chinese",
    "korean",
    "portuguese",
    "turkish",
    "dutch",
    "arabic",
    "czech",
    "swedish",
]
SPEC_TERMS = ["ram", "directx", "processor", "graphics card", "gpu", "cpu", "storage:", "vram", "gb of"]


def _contains(corpus: str, term: str) -> bool:
    return re.search(rf"(?<![a-z0-9]){re.escape(term)}(?![a-z0-9])", corpus) is not None


def check(
    output: dict[str, Any], facts: dict[str, Any], description: str, categories: list[str]
) -> tuple[dict[str, Any], list[str]]:
    """Return the cleaned output and review flags for anything the supplier facts do not support."""
    flags: list[str] = []
    out = dict(output)
    source = fold(" ".join([str(v) for v in facts.values() if v]) + " " + description)
    written = fold(
        " ".join(
            str(out.get(k) or "")
            for k in (
                "title",
                "short_description",
                "long_description",
                "meta_title",
                "meta_description",
                "region_warning",
                "delivery_note",
            )
        )
        + " "
        + " ".join(out.get("tags") or [])
        + " "
        + " ".join(
            str(i)
            for k in ("edition_includes", "activation_steps", "product_pills")
            for i in (out.get(k) or [])
        )
    )

    for label, terms in PLATFORM_TERMS.items():
        if any(_contains(written, t) for t in terms) and not any(_contains(source, t) for t in terms):
            flags.append(f"mentions platform {label}, which is not in the supplier data")
    for term in EDITION_TERMS:
        if _contains(written, term) and not _contains(source, term):
            flags.append(f"mentions '{term}', which is not in the supplier data")
    for term in REGION_TERMS:
        if _contains(written, term) and not _contains(source, term):
            flags.append(f"mentions region '{term}', which is not in the supplier data")
    for term in LANGUAGE_TERMS:
        if _contains(written, term) and not _contains(source, term):
            flags.append(f"mentions language '{term}', which is not in the supplier data")
    if not facts.get("system_requirements") and any(_contains(written, t) for t in SPEC_TERMS):
        flags.append("mentions system requirements, which the supplier did not provide")
    for name in ("developer", "publisher"):
        if not facts.get(name) and _contains(written, name):
            flags.append(f"mentions a {name}, but the supplier gave none")

    cat = out.get("suggested_category")
    if cat:
        match = next((c for c in categories if c.lower() == str(cat).strip().lower()), None)
        if match is None:
            flags.append(f"suggested category '{cat}' does not exist")
        out["suggested_category"] = match

    # SEO metadata, keyword lists and writer notes written into the description belong elsewhere.
    raw_description = str(out.get("long_description") or "")
    _, seo_found = markup.split_seo(raw_description)
    out["long_description"] = markup.clean_description(raw_description)
    for field, value in seo_found.items():
        if not str(out.get(field) or "").strip():
            out[field] = value
    if seo_found:
        flags.append("SEO metadata was written in the description (moved to the SEO fields)")

    title = str(out.get("title") or "").strip()
    if not title:
        raise ValueError("The model returned an empty title")
    out["title"] = title[:300]
    meta_title = str(out.get("meta_title") or "").strip()
    meta_description = str(out.get("meta_description") or "").strip()
    if len(meta_title) > 60:
        flags.append(f"meta title is {len(meta_title)} characters (limit 60)")
    if len(meta_description) > 160:
        flags.append(f"meta description is {len(meta_description)} characters (limit 160)")
    out["meta_title"] = meta_title[:300]
    out["meta_description"] = meta_description[:500]
    out["tags"] = _uniq([fold(t)[:40] for t in (out.get("tags") or [])])[:10]

    images = set(facts.get("image_urls") or [])
    out["image_alt_text"] = {
        i["url"]: str(i.get("alt") or "")[:200]
        for i in (out.get("image_alt_text") or [])
        if isinstance(i, dict) and i.get("url") in images
    }
    missing = [str(m) for m in (out.get("missing_information") or []) if str(m).strip()][:20]
    out["missing_information"] = missing

    out["sections"], section_flags = clean_sections(out, facts, description)
    flags += section_flags
    for k in (*SECTIONS, "faq"):
        out.pop(k, None)
    keyword = re.sub(r"\s+", " ", plain_text(str(out.get("focus_keyword") or ""))).strip()[:120]
    out["focus_keyword"] = keyword
    if keyword and meta_description and fold(keyword) not in fold(meta_description):
        flags.append("meta description does not contain the focus keyword")
    return out, flags


def clean_sections(
    out: dict[str, Any], facts: dict[str, Any], description: str
) -> tuple[dict[str, Any], list[str]]:
    """Store page sections from the model's answer: plain text, length limits, facts-only system requirements
    and Metacritic score."""
    flags: list[str] = []
    sections: dict[str, Any] = {}
    for key, (kind, max_items, max_len) in SECTIONS.items():
        raw = out.get(key)
        if kind == "list":
            items = [re.sub(r"\s+", " ", plain_text(str(i))).strip() for i in (raw or []) if i is not None]
            sections[key] = [i[:max_len] for i in items if i][:max_items]
        else:
            sections[key] = re.sub(r"\s+", " ", plain_text(str(raw or ""))).strip()[:max_len]
    if not facts.get("system_requirements") and sections["system_requirements"]:
        flags.append("wrote system requirements, which the supplier did not provide (removed)")
        sections["system_requirements"] = []
    score = sections["metacritic_score"]
    if score:
        corpus = fold(" ".join(str(v) for v in facts.values() if v) + " " + description)
        if not (score.isdigit() and 0 < int(score) <= 100 and "metacritic" in corpus and score in corpus):
            flags.append(f"Metacritic score '{score}' is not in the supplier data (removed)")
            sections["metacritic_score"] = ""
    faq: list[dict[str, str]] = []
    for item in out.get("faq") or []:
        if not isinstance(item, dict):
            continue
        q = markup.strip_markdown(str(item.get("question") or ""))[:FAQ_MAX_QUESTION]
        a = markup.strip_markdown(str(item.get("answer") or ""))[:FAQ_MAX_ANSWER]
        if q and a and fold(q) not in {fold(f["q"]) for f in faq}:
            faq.append({"q": q, "a": a})
    sections["faq"] = faq[:FAQ_MAX_ITEMS]
    if len(sections["delivery_note"]) > 60:
        flags.append(f"delivery note is {len(sections['delivery_note'])} characters (limit 60)")
    return sections, flags


def structured_info(facts: dict[str, Any]) -> dict[str, Any]:
    """Structured product information always comes from supplier facts, never from the model."""
    keys = (
        "platforms",
        "editions",
        "regions",
        "activation",
        "languages",
        "genres",
        "developer",
        "publisher",
        "release_date",
        "age_rating",
    )
    return {k: facts.get(k) for k in keys if facts.get(k)}


def job_id_str(job_id: uuid.UUID | None) -> str:
    return str(job_id) if job_id else ""
