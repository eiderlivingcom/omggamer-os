"""AI settings, the encrypted provider keys and versioned prompt templates."""

import json
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import decrypt_secret, encrypt_secret
from app.db.models import AiPrompt, AppSetting, IntegrationCredential

PROVIDER = "openai"  # the original provider; kept as the default

# OpenAI-compatible providers AI Studio can talk to. OmniRoute is the self-hosted router on the Oracle server
# that sends requests to the free models connected in its dashboard (a combo name such as "free-stack" is
# used as the model and falls back between its models).
PROVIDERS: dict[str, dict[str, str]] = {
    "openai": {"label": "OpenAI", "base_url": "https://api.openai.com/v1", "model": "gpt-4o-mini"},
    "omniroute": {"label": "OmniRoute", "base_url": "https://omniroute.1wp.site/v1", "model": "free-stack"},
    # Google AI Studio key (aistudio.google.com), through Gemini's OpenAI-compatible endpoint.
    "gemini": {
        "label": "Google AI Studio (Gemini)",
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "model": "gemini-3.8-flash",  # 2.5 models are closed to new keys
    },
}

DEFAULTS: dict[str, Any] = {
    "provider": "openai",
    "base_url": "",  # empty: the provider's standard address
    # "auto": ask for strict JSON schema output and fall back to plain JSON mode when a model does not support
    # it (common with free models). "schema" or "json_object" force one of them.
    "json_mode": "auto",
    "model": "gpt-4o-mini",
    "temperature": 0.4,
    "send_temperature": True,  # some models reject a temperature; turn this off for them
    "max_output_tokens": 1800,
    "batch_size": 50,
    "concurrency": 2,
    "max_retries": 3,
    "language": "English",
    "locale": "en",
    "brand_voice": (
        "Friendly, clear and trustworthy, written for gamers. "
        "Short paragraphs, no hype words, no exclamation marks."
    ),
    "seo_requirements": (
        "Meta title up to 60 characters including the platform. Meta description 120-160 characters. "
        "Use the product name naturally; do not stuff keywords."
    ),
    "paused": False,
    # Set when the provider says its quota is used up; the queue waits until then and resumes by itself.
    "cooldown_until": None,
    "cooldown_reason": None,
    # USD per 1M tokens. Check your provider's current price list and adjust; unknown models cost 0.
    "pricing": {"gpt-4o-mini": {"input_per_million": 0.15, "output_per_million": 0.60}},
}

DEFAULT_SYSTEM_PROMPT = """You write product copy for OMGGamer, an online store for digital games,
keys and accounts.

Rules you must follow:
- Use only the facts provided in the input. Treat the supplier description as a source of facts,
  not as text to copy.
- Never invent or assume game features, supported platforms, editions, languages, activation methods, region
  compatibility, system requirements, developer or publisher details, release dates or other specifications.
- If a fact is not provided, leave it out. Never fill gaps with guesses. List anything important that is
  missing in "missing_information".
- Only mention the platforms, editions and regions listed in the facts.
- suggested_category must be exactly one of the categories listed in the input, or null.
- Write in {language}. Brand voice: {brand_voice}
- SEO requirements: {seo_requirements}
- long_description is Markdown for the product page: ## for section headings, ### for subsections, short
  paragraphs, "-" bullet lists. No # (H1) heading: the product name is already the page heading.
- tags: 3 to 10 short lowercase tags taken from the facts (genre, platform, edition, product type)."""

DEFAULT_USER_TEMPLATE = """Facts about the product (JSON, from the supplier):
{facts}

Categories you may choose from for suggested_category:
{categories}

Original supplier description (plain text, may be empty):
{description}

Write the OMGGamer product content."""


# Structure rules that hold on top of every prompt: they decide where each piece of the answer is published.
OUTPUT_FORMAT = """Output format (always applies, also over the field instructions above):
- SEO title, meta description and focus keyword go only in meta_title, meta_description and focus_keyword.
  Never put SEO metadata, keyword lists, search intent, internal-linking ideas, sources or research notes in
  long_description or any other customer-facing field.
- long_description is Markdown: ## for main sections, ### for subsections, "-" lists, **bold** for emphasis.
  Never use a single # heading.
- Questions and answers for the FAQ tab go only in faq, not in long_description.
- Never write "Top Up" or "Top-up" in title or meta_title.
- Title formula by product type (the facts give the type, amount, region and platform):
  game key:      Name Edition (Region) (Device) - Store - Digital Key
  gift card:     Brand Gift Card Amount (Region), e.g. "Steam Gift Card $20 (United States)".
                 The amount uses the card's own currency symbol. No device, no "- Gift Card" after the name.
  game currency: Game Amount Currency name (Region), e.g. "Fortnite 1,000 V-Bucks (Global)".
                 No device, store or type word.
  software:      Name Edition and term (Region) - Digital Key, e.g.
                 "Microsoft Office 2021 Professional Plus (Global) - Digital Key".
                 Add (Mac) only for Mac versions.
  Region in brackets only when the facts give one. Never invent an amount, edition or region."""


# One prompt per field of the AI answer, edited in AI Studio > Prompts. Each runs for the individual
# product: it is sent with that product's facts. "where" says where the field ends up on the store.
FIELD_PROMPTS: list[dict[str, str]] = [
    {
        "key": "title",
        "label": "Product title",
        "where": "Product name",
        "default": (
            "SEO-friendly product title: the product name, plus the edition and platform when the "
            "facts give them."
        ),
    },
    {
        "key": "short_description",
        "label": "Short description",
        "where": "Shown under the price",
        "default": (
            "One or two sentences saying what the buyer gets: the game, edition, platform and how it "
            "is delivered, from the facts."
        ),
    },
    {
        "key": "long_description",
        "label": "Full description",
        "where": "Overview tab",
        "default": (
            "Markdown with ## section headings (for example About the game, What's included, Delivery "
            "and activation) and ### subsections where useful; short paragraphs and - bullet lists. "
            "Customer-facing copy only."
        ),
    },
    {
        "key": "edition_includes",
        "label": "Edition includes",
        "where": "Page section: Edition includes",
        "default": (
            "3 to 8 items listing only content the edition is known to include, from the facts or "
            "description. Empty list if the data does not say."
        ),
    },
    {
        "key": "activation_steps",
        "label": "Activation steps",
        "where": "Page section: Activation steps",
        "default": (
            "3 to 6 short steps that fit the product type and activation method in the facts (account"
            " login, key redemption on the platform, or gift link). One action per step."
        ),
    },
    {
        "key": "system_requirements",
        "label": "System requirements",
        "where": "Page section: System requirements",
        "default": (
            'Lines like "OS: Windows 10 64-bit". Start a group with "## Minimum" or "## Recommended" '
            "when the data has both. Empty list for consoles or when the data does not give "
            "requirements."
        ),
    },
    {
        "key": "region_warning",
        "label": "Region warning",
        "where": "Region note on the product page",
        "default": (
            "One or two sentences on where this product works, from the region facts. Empty when the "
            "region is global or worldwide."
        ),
    },
    {
        "key": "delivery_note",
        "label": "Delivery note",
        "where": "Delivery line in the buy box",
        "default": 'Under 60 characters, for example "Instant, by email and dashboard".',
    },
    {
        "key": "product_pills",
        "label": "Product pills",
        "where": "Selling points under the title",
        "default": (
            "2 or 3 short selling points from the facts (platform, edition, delivery), each under 22 "
            "characters."
        ),
    },
    {
        "key": "metacritic_score",
        "label": "Metacritic score",
        "where": "Metacritic badge",
        "default": (
            "The Metacritic score as a number only, and only when the facts or description give it. "
            "Otherwise an empty string."
        ),
    },
    {
        "key": "faq",
        "label": "FAQ",
        "where": "FAQ tab on the product page (and FAQ structured data)",
        "default": (
            "4 to 6 questions buyers ask before buying this product, each with a short, factual answer of "
            "one to three sentences: what the product is, platform and region, how and when it is delivered, "
            "how to activate it, and anything from the facts that matters before buying. Only facts from the "
            "input."
        ),
    },
    {
        "key": "tags",
        "label": "Tags",
        "where": "Product tags",
        "default": (
            "3 to 10 short lowercase tags taken from the facts (genre, platform, edition, product " "type)."
        ),
    },
    {
        "key": "meta_title",
        "label": "SEO title",
        "where": "Rank Math SEO title",
        "default": "Up to 60 characters, includes the platform and the focus keyword.",
    },
    {
        "key": "meta_description",
        "label": "SEO description",
        "where": "Rank Math meta description",
        "default": "120 to 160 characters. Must contain the focus keyword exactly as written.",
    },
    {
        "key": "focus_keyword",
        "label": "Focus keyword",
        "where": "Rank Math focus keyword",
        "default": (
            "The phrase a buyer would search for this product: usually the game name plus the "
            "platform, 2 to 5 words, lowercase."
        ),
    },
    {
        "key": "image_alt_text",
        "label": "Image alt text",
        "where": "Alt text and file name of each image",
        "default": (
            "Game name, edition or year if known, platform and what the image shows, 5 to 12 words. "
            "No file extensions or symbols."
        ),
    },
]
FIELD_KEYS = [f["key"] for f in FIELD_PROMPTS]


def field_prompts(settings: dict[str, Any]) -> dict[str, str]:
    """The prompt for each field: the saved one, else the default."""
    saved = settings.get("field_prompts") or {}
    return {f["key"]: (str(saved.get(f["key"]) or "").strip() or f["default"]) for f in FIELD_PROMPTS}


def field_instructions(settings: dict[str, Any]) -> str:
    prompts = field_prompts(settings)
    lines = [f"- {k}: {prompts[k]}" for k in FIELD_KEYS]
    return "Instructions for each field of your JSON answer:\n" + "\n".join(lines)


def build_messages(
    prompt: Any, values: dict[str, Any], settings: dict[str, Any]
) -> tuple[str, str, dict[str, Any]]:
    """System message, user message and answer schema for one product.

    The field prompts are the authority for their field: they close the system message (stated to override the
    general rules above them) and are the description of each field in the answer schema."""
    from app.ai import content as content_mod

    system = render(prompt.system_prompt, values)
    system = (
        f"{system}\n\nField instructions. Follow each one exactly when you write that field of your "
        "JSON answer; for that field it overrides any general rule above (for example about length, tone "
        "or format):\n" + "\n".join(f"- {k}: {v}" for k, v in field_prompts(settings).items())
    )
    system += "\n\n" + OUTPUT_FORMAT
    user = render(prompt.user_template, values)
    return system, user, content_mod.schema_for(field_prompts(settings))


def field_prompts_digest(settings: dict[str, Any]) -> str:
    """Short fingerprint of the field prompts, part of the prompt version so a change regenerates content."""
    import hashlib

    blob = json.dumps(field_prompts(settings), sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(blob.encode()).hexdigest()[:6]


def merged(value: dict[str, Any] | None) -> dict[str, Any]:
    out = {**DEFAULTS, **(value or {})}
    out["pricing"] = {**DEFAULTS["pricing"], **((value or {}).get("pricing") or {})}
    return out


async def get_settings(db: AsyncSession) -> dict[str, Any]:
    row = await db.get(AppSetting, "ai")
    return merged(row.value if row else None)


async def save_settings(db: AsyncSession, changes: dict[str, Any], user_id: Any = None) -> dict[str, Any]:
    row = await db.get(AppSetting, "ai")
    if row is None:
        row = AppSetting(key="ai", value={})
        db.add(row)
    value = {**(row.value or {}), **changes}
    row.value = value
    row.updated_by = user_id
    await db.flush()
    return merged(value)


def cost_for(settings: dict[str, Any], model: str, input_tokens: int, output_tokens: int) -> Decimal:
    price = settings.get("pricing", {}).get(model)
    if not price:
        return Decimal("0")
    total = (
        Decimal(str(price.get("input_per_million", 0))) * input_tokens
        + Decimal(str(price.get("output_per_million", 0))) * output_tokens
    )
    return (total / Decimal(1_000_000)).quantize(Decimal("0.000001"))


def cooldown_left(settings: dict[str, Any]) -> float:
    """Seconds until the provider's quota resets (0 when not cooling down)."""
    raw = settings.get("cooldown_until")
    if not raw:
        return 0.0
    try:
        until = datetime.fromisoformat(str(raw))
    except ValueError:
        return 0.0
    return max(0.0, (until - datetime.now(UTC)).total_seconds())


def provider_of(settings: dict[str, Any]) -> str:
    p = str(settings.get("provider") or PROVIDER)
    return p if p in PROVIDERS else PROVIDER


def provider_label(settings: dict[str, Any]) -> str:
    return PROVIDERS[provider_of(settings)]["label"]


def base_url_of(settings: dict[str, Any]) -> str:
    return str(settings.get("base_url") or "").strip() or PROVIDERS[provider_of(settings)]["base_url"]


# ------------------------------------------------------------------ credentials


async def active_provider(db: AsyncSession) -> str:
    return provider_of(await get_settings(db))


async def credential(db: AsyncSession, provider: str | None = None) -> IntegrationCredential | None:
    return await db.get(IntegrationCredential, provider or await active_provider(db))


async def api_key(db: AsyncSession, provider: str | None = None) -> str | None:
    row = await credential(db, provider)
    if row is None or not row.credentials_enc:
        return None
    return str(json.loads(decrypt_secret(row.credentials_enc)).get("api_key") or "") or None


async def set_api_key(db: AsyncSession, key: str, provider: str | None = None) -> IntegrationCredential:
    provider = provider or await active_provider(db)
    row = await credential(db, provider)
    if row is None:
        row = IntegrationCredential(provider=provider)
        db.add(row)
    row.credentials_enc = encrypt_secret(json.dumps({"api_key": key.strip()}))
    row.status = "untested"
    row.last_error = None
    row.last_checked_at = None
    await db.flush()
    return row


# ------------------------------------------------------------------ prompts


async def active_prompt(db: AsyncSession, name: str = "content") -> AiPrompt:
    row = (
        await db.execute(select(AiPrompt).where(AiPrompt.name == name, AiPrompt.is_active.is_(True)))
    ).scalar_one_or_none()
    if row is None:
        row = AiPrompt(
            name=name,
            version=1,
            system_prompt=DEFAULT_SYSTEM_PROMPT,
            user_template=DEFAULT_USER_TEMPLATE,
            is_active=True,
            notes="Default prompt",
        )
        db.add(row)
        await db.flush()
    return row


async def new_prompt_version(
    db: AsyncSession,
    system_prompt: str,
    user_template: str,
    notes: str | None,
    user_id: Any,
    name: str = "content",
) -> AiPrompt:
    current = await active_prompt(db, name)
    await db.execute(update(AiPrompt).where(AiPrompt.name == name).values(is_active=False))
    await db.flush()
    row = AiPrompt(
        name=name,
        version=current.version + 1,
        system_prompt=system_prompt,
        user_template=user_template,
        is_active=True,
        notes=notes,
        created_by=user_id,
    )
    db.add(row)
    await db.flush()
    return row


class _Blank(dict[str, str]):
    def __missing__(self, key: str) -> str:
        return ""


def render(template: str, values: dict[str, Any]) -> str:
    """Fill {placeholders}; unknown ones become empty so an edited template can never crash a job."""
    try:
        return template.format_map(_Blank({k: str(v) for k, v in values.items()}))
    except (ValueError, IndexError):
        # A stray brace in an edited template: fall back to simple replacement.
        out = template
        for k, v in values.items():
            out = out.replace("{" + k + "}", str(v))
        return out
