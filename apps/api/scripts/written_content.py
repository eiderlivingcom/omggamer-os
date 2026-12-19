"""Content written outside the AI queue (e.g. by Claude in a chat), saved exactly like AI Studio's own output.

    # facts for products, by SKU (and the current prompt + field prompts with --prompt)
    docker compose exec -T api python - facts OMG-G060716 OMG-D060720 [--prompt] < apps/api/scripts/written_content.py

    # in-stock products with no content yet, most supplier stock first
    docker compose exec -T api python - pick 25 < apps/api/scripts/written_content.py

    # the api container does not mount the repo: copy the batch in first
    docker compose cp apps/api/data/written/b01.json api:/tmp/b.json

    # dry run: the same checks and the review flags each row would get, plus the category names; saves nothing
    docker compose exec -T api python - check /tmp/b.json < apps/api/scripts/written_content.py

    # save content: a JSON list of {"sku": ..., "content": {<AI Studio answer fields>}}
    docker compose exec -T api python - save /tmp/b.json < apps/api/scripts/written_content.py

Saving runs the same checks as AI Studio (content.check), stores a new current version with status
"pending_review" so it appears in AI Studio to approve, and moves draft products to review. Nothing is
published; supplier data is never changed.
"""

import asyncio
import json
import sys
from datetime import UTC, datetime

from sqlalchemy import select

from app.ai import content as content_mod
from app.ai import settings as ai_settings
from app.catalogue.repositories import ContentRepository
from app.db.models import Product
from app.db.session import get_sessionmaker

MODEL = "claude (written in chat)"
LIST_CAP = 40  # long fact lists (hundreds of gift card values or supplier titles) are cut in the facts printout


async def product_by_sku(db, sku: str) -> Product | None:
    return (await db.execute(select(Product).where(Product.sku == sku))).scalars().first()


async def facts(skus: list[str], with_prompt: bool) -> None:
    async with get_sessionmaker()() as db:
        if with_prompt:
            settings = await ai_settings.get_settings(db)
            prompt = await ai_settings.active_prompt(db)
            print(json.dumps({"system_prompt": prompt.system_prompt, "user_template": prompt.user_template,
                              "field_prompts": ai_settings.field_prompts(settings)}, ensure_ascii=False))
        for sku in skus:
            p = await product_by_sku(db, sku)
            if p is None:
                print(json.dumps({"sku": sku, "error": "not found"}))
                continue
            f, description, images = await content_mod.gather(db, p)
            f = {k: (v[:LIST_CAP] + [f"... {len(v) - LIST_CAP} more"] if isinstance(v, list) and len(v) > LIST_CAP else v)
                 for k, v in f.items()}
            print(json.dumps({"sku": sku, "type": p.product_type, "facts": f, "description": description[:2500],
                              "images": images[:8]}, ensure_ascii=False, default=str))


PICK_SQL = """
select p.sku, p.product_type, p.canonical_title, sum(o.available_quantity) as qty, count(distinct o.id) as offers
from products p
join supplier_products sp on sp.product_id = p.id
join supplier_offers o on o.supplier_product_id = sp.id
where o.availability_status = 'in_stock' and o.available_quantity > 0 and p.sku is not null
  and p.master_product_id is null and p.product_status not in ('archived', 'merged')
  and not exists (select 1 from product_content c where c.product_id = p.id and c.is_current)
group by p.sku, p.product_type, p.canonical_title
order by sum(o.available_quantity) desc, count(distinct o.id) desc
limit :n
"""


async def pick(n: int) -> None:
    """In-stock products with no content yet, most supplier stock first."""
    from sqlalchemy import text

    async with get_sessionmaker()() as db:
        for row in (await db.execute(text(PICK_SQL), {"n": n})).all():
            print(*row, sep=" | ")


async def save(path: str, dry_run: bool = False) -> None:
    rows = json.load(open(path, encoding="utf-8"))
    async with get_sessionmaker()() as db:
        categories = await content_mod.category_names(db)
        for row in rows:
            p = await product_by_sku(db, row["sku"])
            if p is None:
                print(row["sku"], "not found")
                continue
            f, description, _ = await content_mod.gather(db, p)
            data = dict(row["content"])
            data.setdefault("missing_information", [])
            try:
                clean, flags = content_mod.check(data, f, description, categories)
            except ValueError as exc:
                print(row["sku"], "REJECTED by checks:", exc)
                continue
            missing = clean.pop("missing_information")
            flags_all = flags + [f"missing: {m}" for m in missing]
            if dry_run:
                print(row["sku"], "would save", ("flags: " + "; ".join(flags_all)) if flags_all else "clean")
                continue
            await ContentRepository(db).add_version(
                p.id,
                "en",
                {
                    "origin": "ai",
                    "title": clean["title"],
                    "short_description": clean["short_description"],
                    "long_description": clean["long_description"],
                    "meta_title": clean["meta_title"],
                    "meta_description": clean["meta_description"],
                    "focus_keyword": clean["focus_keyword"] or None,
                    "sections": clean["sections"],
                    "tags": clean["tags"],
                    "image_alt_text": clean["image_alt_text"],
                    "suggested_category": clean["suggested_category"],
                    "structured_info": content_mod.structured_info(f),
                    "review_flags": flags_all,
                    "content_status": "pending_review",
                    "model": MODEL,
                    "prompt_version": "written-v1",
                    "generated_at": datetime.now(UTC),
                    "source_hash": content_mod.source_hash(f, description),
                },
            )
            if p.product_status == "draft":
                p.product_status = "review"
            print(row["sku"], "saved", ("flags: " + "; ".join(flags_all)) if flags_all else "clean")
        if dry_run:
            print("categories:", " | ".join(categories))
        else:
            await db.commit()


if __name__ == "__main__":
    args = sys.argv[1:]
    if args and args[0] == "facts":
        asyncio.run(facts([a for a in args[1:] if not a.startswith("--")], "--prompt" in args))
    elif args and args[0] == "pick":
        asyncio.run(pick(int(args[1]) if len(args) > 1 else 25))
    elif len(args) == 2 and args[0] in ("save", "check"):
        asyncio.run(save(args[1], dry_run=args[0] == "check"))
    else:
        print(__doc__)
