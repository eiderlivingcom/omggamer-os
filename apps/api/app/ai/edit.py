"""Hand edits of AI-written store content (product-wide text and per-listing text).

An edit is saved as approved text (for someone allowed to approve), so the next publish sends it to the
store. Product-wide text is versioned (an edit is a new, manual version); a listing's text is replaced in
place and the listing is marked to receive it again (its pushed version is cleared)."""

import re
from typing import Any

from pydantic import BaseModel, Field

from app.ai.content import FAQ_MAX_ANSWER, FAQ_MAX_ITEMS, FAQ_MAX_QUESTION, SECTIONS


class FaqIn(BaseModel):
    q: str = Field(max_length=FAQ_MAX_QUESTION)
    a: str = Field(max_length=FAQ_MAX_ANSWER)


class SectionsIn(BaseModel):
    edition_includes: list[str] | None = Field(default=None, max_length=12)
    activation_steps: list[str] | None = Field(default=None, max_length=10)
    system_requirements: list[str] | None = Field(default=None, max_length=40)
    product_pills: list[str] | None = Field(default=None, max_length=3)
    region_warning: str | None = Field(default=None, max_length=400)
    delivery_note: str | None = Field(default=None, max_length=80)
    faq: list[FaqIn] | None = Field(default=None, max_length=FAQ_MAX_ITEMS)


class ContentEditIn(BaseModel):
    """Only the fields sent are changed. An empty text clears that field."""

    title: str | None = Field(default=None, max_length=300)
    short_description: str | None = Field(default=None, max_length=2000)
    long_description: str | None = Field(default=None, max_length=30000)
    meta_title: str | None = Field(default=None, max_length=300)
    meta_description: str | None = Field(default=None, max_length=500)
    focus_keyword: str | None = Field(default=None, max_length=120)
    sections: SectionsIn | None = None


class ListingEditIn(ContentEditIn):
    listing: str = Field(default="", max_length=60)


def _line(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip()


def merged_sections(current: dict[str, Any] | None, edit: SectionsIn | None) -> dict[str, Any]:
    """The current sections with the edited ones replaced (lists and texts cut to the store's limits)."""
    out = dict(current or {})
    if edit is None:
        return out
    for key, value in edit.model_dump(exclude_none=True).items():
        if key == "faq":
            out["faq"] = [
                {"q": _line(i["q"]), "a": i["a"].strip()} for i in value if _line(i["q"]) and i["a"].strip()
            ]
            continue
        kind, max_items, max_len = SECTIONS[key]
        if kind == "list":
            out[key] = [_line(i)[:max_len] for i in value if _line(i)][:max_items]
        else:
            out[key] = _line(value)[:max_len]
    return out


def apply_text(target: Any, edit: ContentEditIn) -> list[str]:
    """Write the edited fields onto a content row. Returns warnings (they do not stop the save)."""
    for field in (
        "title",
        "short_description",
        "long_description",
        "meta_title",
        "meta_description",
        "focus_keyword",
    ):
        value = getattr(edit, field)
        if value is None:
            continue
        value = value.strip() if field == "long_description" else _line(value)
        if field == "title" and not value:
            continue  # a product always keeps a title
        setattr(target, field, value or None)
    warnings = []
    if len(target.meta_title or "") > 60:
        warnings.append(f"SEO title is {len(target.meta_title)} characters (Google shows about 60).")
    if len(target.meta_description or "") > 160:
        warnings.append(
            f"Meta description is {len(target.meta_description)} characters (Google shows about 160)."
        )
    kw = (target.focus_keyword or "").lower()
    if kw and target.meta_description and kw not in target.meta_description.lower():
        warnings.append("The meta description does not contain the focus keyword.")
    return warnings
