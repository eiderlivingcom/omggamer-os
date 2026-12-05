"""AI descriptions: SEO metadata out, notes out, Markdown -> store HTML."""

from app.ai import markup
from app.publishing.runner import faq_meta, seo_payload

SAMPLE = """### SEO Metadata
- **SEO Title:** Bohnice: Within The Mind PC - Steam Key
- **Meta Description:** Buy your Bohnice Steam key. Explore the abandoned Prague asylum.
- **Primary Keyword:** bohnice within the mind pc
- **Secondary Keywords:** bohnice steam key, asylum horror game

---

# Bohnice: Within The Mind PC Steam Edition: Comprehensive Guide

## 1. Game Overview

### Game Overview
Bohnice is a first-person **psychological horror** game.
It is set in Prague.

### What This Edition Includes
- Base game
- Full campaign

| Product Attribute | Details |
| :--- | :--- |
| **Developer** | Anaro Games |
| Platform | PC (Steam) |

## Internal Linking Suggestions
* **Horror hub:** anchor text "horror games"

### Research & Fact-Check Notes
* Developer: Anaro Games.
"""


def test_split_seo_finds_values() -> None:
    _, found = markup.split_seo(SAMPLE)
    assert found == {
        "meta_title": "Bohnice: Within The Mind PC - Steam Key",
        "meta_description": "Buy your Bohnice Steam key. Explore the abandoned Prague asylum.",
        "focus_keyword": "bohnice within the mind pc",
    }


def test_clean_description_keeps_only_customer_copy() -> None:
    text = markup.clean_description(SAMPLE)
    for gone in (
        "SEO",
        "Keyword",
        "Internal Linking",
        "Research",
        "Comprehensive Guide",
        "\n---\n",
        "anchor text",
    ):
        assert gone not in text, gone
    assert text.startswith("## Game Overview\n")  # numbering gone, repeated "### Game Overview" dropped
    assert "### What This Edition Includes" in text


def test_to_html_structures_the_description() -> None:
    out = markup.to_html(markup.clean_description(SAMPLE))
    assert out.startswith(
        "<h2>Game Overview</h2><p>Bohnice is a first-person <strong>psychological horror</strong>"
    )
    assert "<h3>What This Edition Includes</h3><ul><li>Base game</li><li>Full campaign</li></ul>" in out
    assert "<table><thead><tr><th>Product Attribute</th><th>Details</th></tr></thead>" in out
    assert "<td><strong>Developer</strong></td><td>Anaro Games</td>" in out
    assert "#" not in out and "**" not in out and "|" not in out


def test_to_html_plain_text_and_escaping() -> None:
    assert markup.to_html("First para.\n\nSecond <b>para</b> & more.") == (
        "<p>First para.</p><p>Second &lt;b&gt;para&lt;/b&gt; &amp; more.</p>"
    )
    assert markup.to_html("1. Open Steam\n2. Redeem") == "<ol><li>Open Steam</li><li>Redeem</li></ol>"


class _Content:
    long_description = SAMPLE
    meta_title = ""
    meta_description = "Own description"
    focus_keyword = None


def test_seo_payload_fills_empty_fields_from_old_descriptions() -> None:
    assert seo_payload(_Content()) == {
        "title": "Bohnice: Within The Mind PC - Steam Key",
        "description": "Own description",
        "focus_keyword": "bohnice within the mind pc",
    }


def test_faq_meta() -> None:
    assert faq_meta([{"q": "Is it global?", "a": "Yes."}, {"q": "", "a": "x"}]) == (
        '[{"q": "Is it global?", "a": "Yes."}]'
    )
    assert faq_meta([]) == "" and faq_meta(None) == ""


def test_store_slug_uses_the_focus_keyword() -> None:
    from types import SimpleNamespace

    from app.publishing.runner import store_slug

    assert store_slug("red dead redemption 2 pc", "Long Title", None, "") == "red-dead-redemption-2-pc"
    assert store_slug(None, "Hades - Digital Key", None, "") == "hades-digital-key"
    g = SimpleNamespace(
        edition="ultimate", edition_label="Ultimate Edition", region="Europe", platform="PC", type="key"
    )
    assert store_slug("red dead redemption 2 pc", "x", g, "pc-europe") == (
        "red-dead-redemption-2-pc-ultimate-edition-europe"
    )
