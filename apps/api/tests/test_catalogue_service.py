"""CatalogueService: grouping, idempotent ingest, offer updates, fact protection, merges and categories."""

import asyncio
import uuid
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from app.catalogue.schemas import NormalizedMedia, NormalizedOffer, NormalizedProduct
from app.catalogue.services import CatalogueService
from app.core.errors import AppError
from app.db.models import (
    Product,
    ProductCategory,
    ProductCategoryMapping,
    ProductMedia,
    ProductVariant,
    Supplier,
    SupplierOffer,
    SupplierProduct,
)
from app.db.session import get_sessionmaker


def item(
    ext: str,
    title: str,
    platform: str,
    region: str = "Global",
    edition: str | None = None,
    offers: list[NormalizedOffer] | None = None,
    **kw,
) -> NormalizedProduct:  # type: ignore[no-untyped-def]
    return NormalizedProduct(
        external_product_id=ext,
        original_title=title,
        base_title=kw.pop("base_title", "Star Wars Outlaws"),
        platform=platform,
        region=region,
        edition=edition,
        activation_type=kw.pop("activation_type", "key"),
        offers=offers
        if offers is not None
        else [
            NormalizedOffer(external_offer_id=f"{ext}-a", currency="eur", price=Decimal("59.99"), quantity=4)
        ],
        raw_payload={"kinguinId": ext, "name": title, **kw.pop("raw", {})},
        **kw,
    )


async def _kinguin(db) -> Supplier:  # type: ignore[no-untyped-def]
    return (await db.execute(select(Supplier).where(Supplier.code == "kinguin"))).scalar_one()


async def count(db, model) -> int:  # type: ignore[no-untyped-def]
    return int(await db.scalar(select(func.count()).select_from(model)) or 0)


async def test_variants_of_one_game_share_a_master_product() -> None:
    async with get_sessionmaker()() as db:
        k = await _kinguin(db)
        svc = CatalogueService(db)
        a = await svc.ingest(
            k,
            item(
                "1",
                "Star Wars Outlaws Gold Edition (PS5) Digital Key (Global)",
                "PS5",
                edition="Gold Edition",
            ),
        )
        b = await svc.ingest(
            k,
            item(
                "2",
                "Star Wars Outlaws Standard Edition (PC) Digital Key",
                "Steam",
                edition="Standard Edition",
            ),
        )
        c = await svc.ingest(
            k,
            item("3", "Star Wars Outlaws PS5 Account", "PS5", activation_type="account", product_type="game"),
        )
        await db.commit()
        assert a.product_created and not b.product_created and not c.product_created
        assert a.product_id == b.product_id == c.product_id
        assert len({a.variant_id, b.variant_id, c.variant_id}) == 3
        p = await db.get(Product, a.product_id)
        assert p is not None and p.canonical_title == "Star Wars Outlaws" and p.slug == "star-wars-outlaws"
        assert await count(db, Product) == 1 and await count(db, ProductVariant) == 3
        assert await count(db, SupplierProduct) == 3 and await count(db, SupplierOffer) == 3


async def test_two_supplier_records_for_one_variant_share_it() -> None:
    async with get_sessionmaker()() as db:
        k = await _kinguin(db)
        svc = CatalogueService(db)
        a = await svc.ingest(k, item("10", "Star Wars Outlaws PC Steam Key", "Steam"))
        b = await svc.ingest(k, item("11", "Star Wars Outlaws (PC) Steam CD Key Global", "Steam"))
        await db.commit()
        assert a.variant_id == b.variant_id and a.supplier_product_id != b.supplier_product_id
        assert await count(db, SupplierOffer) == 2  # two sellers' offers on the same variant


async def test_ingest_is_idempotent_and_detects_changes() -> None:
    async with get_sessionmaker()() as db:
        k = await _kinguin(db)
        svc = CatalogueService(db)
        first = await svc.ingest(k, item("20", "Star Wars Outlaws PC Steam Key", "Steam"))
        again = await svc.ingest(k, item("20", "Star Wars Outlaws PC Steam Key", "Steam"))
        await db.commit()
        assert first.status == "created" and again.status == "unchanged"
        assert (
            await count(db, SupplierProduct),
            await count(db, ProductVariant),
            await count(db, SupplierOffer),
        ) == (1, 1, 1)

        changed = item(
            "20",
            "Star Wars Outlaws PC Steam Key",
            "Steam",
            offers=[
                NormalizedOffer(external_offer_id="20-b", currency="EUR", price=Decimal("49.50"), quantity=1)
            ],
            raw={"price": 49.5},
        )
        res = await svc.ingest(k, changed)
        await db.commit()
        assert res.status == "updated" and res.offers_upserted == 1 and res.offers_marked_unavailable == 1
        offers = {o.external_offer_id: o for o in (await db.execute(select(SupplierOffer))).scalars()}
        assert offers["20-a"].availability_status == "unavailable" and offers["20-a"].available_quantity == 0
        assert offers["20-b"].supplier_price == Decimal("49.5000")


async def test_original_supplier_data_is_kept_and_edits_are_not_overwritten() -> None:
    async with get_sessionmaker()() as db:
        k = await _kinguin(db)
        svc = CatalogueService(db)
        res = await svc.ingest(
            k,
            item(
                "30",
                "Star Wars Outlaws PC",
                "Steam",
                developer="Massive",
                publisher="Ubisoft",
                original_description="<p>Supplier text</p>",
            ),
        )
        await db.commit()
        p = await db.get(Product, res.product_id)
        assert p is not None and p.developer == "Massive"
        p.developer = "Massive Entertainment"  # edited in OMGGamer OS
        p.canonical_title = "Star Wars Outlaws"
        await db.commit()
        await svc.ingest(
            k,
            item(
                "30",
                "Star Wars Outlaws PC",
                "Steam",
                developer="Massive",
                publisher="Ubisoft",
                original_description="<p>New supplier text</p>",
                raw={"v": 2},
            ),
        )
        await db.commit()
        await db.refresh(p)
        sp = (await db.execute(select(SupplierProduct))).scalar_one()
        assert p.developer == "Massive Entertainment"
        assert sp.original_description == "<p>New supplier text</p>" and sp.raw_payload["v"] == 2


async def test_parallel_ingest_does_not_duplicate_master_products() -> None:
    titles = [
        ("40", "Star Wars Outlaws PS5 Key", "PS5"),
        ("41", "Star Wars Outlaws Xbox Key", "Xbox"),
        ("42", "Star Wars Outlaws PC Key", "Steam"),
        ("43", "Star Wars Outlaws Switch Key", "Switch"),
    ]

    async def run(ext: str, title: str, platform: str) -> None:
        async with get_sessionmaker()() as db:
            await CatalogueService(db).ingest(await _kinguin(db), item(ext, title, platform))
            await db.commit()

    await asyncio.gather(*(run(*t) for t in titles))
    async with get_sessionmaker()() as db:
        assert await count(db, Product) == 1 and await count(db, ProductVariant) == 4


async def test_media_and_supplier_genres_map_to_existing_categories() -> None:
    async with get_sessionmaker()() as db:
        db.add(ProductCategory(name="Action", slug="action"))
        await db.commit()
        k = await _kinguin(db)
        res = await CatalogueService(db).ingest(
            k,
            item(
                "50",
                "Star Wars Outlaws PC",
                "Steam",
                genres=["Action", "Unknown Genre"],
                media=[
                    NormalizedMedia(url="https://cdn.example/cover.jpg", media_type="cover"),
                    NormalizedMedia(url="https://cdn.example/1.jpg"),
                ],
            ),
        )
        await db.commit()
        maps = (await db.execute(select(ProductCategoryMapping))).scalars().all()
        assert len(maps) == 1 and maps[0].product_id == res.product_id and maps[0].source == "supplier"
        assert await count(db, ProductMedia) == 2


async def test_merge_moves_everything_and_keeps_a_pointer() -> None:
    async with get_sessionmaker()() as db:
        k = await _kinguin(db)
        svc = CatalogueService(db)
        a = await svc.ingest(k, item("60", "Star Wars Outlaws PC", "Steam"))
        b = await svc.ingest(
            k, item("61", "SW Outlaws PC", "Steam", base_title="SW Outlaws")
        )  # same variant, wrong grouping
        c = await svc.ingest(k, item("62", "SW Outlaws PS5", "PS5", base_title="SW Outlaws"))
        await db.commit()
        assert a.product_id != b.product_id
        target = await svc.merge(b.product_id, a.product_id)
        await db.commit()
        assert target.id == a.product_id
        src = await db.get(Product, b.product_id)
        assert src is not None and src.product_status == "merged" and src.master_product_id == a.product_id
        variants = (
            (await db.execute(select(ProductVariant).where(ProductVariant.product_id == a.product_id)))
            .scalars()
            .all()
        )
        assert {v.platform for v in variants} == {"Steam", "PS5"}  # duplicate Steam variant folded into one
        sps = (await db.execute(select(SupplierProduct))).scalars().all()
        assert {sp.product_id for sp in sps} == {a.product_id}
        steam = next(v for v in variants if v.platform == "Steam")
        assert {sp.variant_id for sp in sps if sp.external_product_id in ("60", "61")} == {steam.id}
        assert c.variant_id in {v.id for v in variants}

        # Re-ingesting a record that belonged to the merged product lands on the surviving product.
        again = await svc.ingest(
            k, item("61", "SW Outlaws PC", "Steam", base_title="SW Outlaws", raw={"v": 2})
        )
        await db.commit()
        assert again.product_id == a.product_id

        with pytest.raises(AppError):
            await svc.merge(b.product_id, a.product_id)  # already merged
        with pytest.raises(AppError):
            await svc.merge(a.product_id, a.product_id)


async def test_category_move_rejects_cycles() -> None:
    async with get_sessionmaker()() as db:
        svc = CatalogueService(db)
        games = await svc.create_category("Games", None, None, 0)
        pc = await svc.create_category("PC Games", games.id, None, 0)
        action = await svc.create_category("Action", pc.id, None, 0)
        await db.commit()
        assert action.slug == "action"
        with pytest.raises(AppError, match="own subcategories"):
            await svc.move_category(games, action.id)
        with pytest.raises(AppError):
            await svc.move_category(games, games.id)
        await svc.move_category(action, games.id)
        await db.commit()
        dup = await svc.create_category("Action", None, None, 0)
        assert dup.slug == "action-2"
        with pytest.raises(AppError, match="subcategories first"):
            await svc.delete_category(games)


async def test_gift_card_face_values_are_separate_products_and_existing_ones_split() -> None:
    from app.catalogue import amounts

    async with get_sessionmaker()() as db:
        k = await _kinguin(db)
        svc = CatalogueService(db)
        a = await svc.ingest(
            k,
            item(
                "g1",
                "PlayStation Network Card 15 GBP (UK)",
                "PlayStation 4",
                region="United Kingdom",
                base_title="PlayStation Network Card",
                product_type="gift_card",
                activation_type="gift_card",
            ),
        )
        b = await svc.ingest(
            k,
            item(
                "g2",
                "PlayStation Network Card 25 GBP (UK)",
                "PlayStation 4",
                region="United Kingdom",
                base_title="PlayStation Network Card",
                product_type="gift_card",
                activation_type="gift_card",
            ),
        )
        assert a.product_id != b.product_id
        pa = await db.get(Product, a.product_id)
        assert pa is not None and pa.canonical_title == "PlayStation Network Card 15 GBP"

        # An old product that already mixes both amounts is split by face value.
        old = Product(
            canonical_title="PSN Mixed", slug="psn-mixed", match_key="psn mixed", product_type="gift_card"
        )
        db.add(old)
        await db.flush()
        v = ProductVariant(
            product_id=old.id, sku="OMG-OLD-1", platform="PlayStation 4", region="Global", variant_key="x"
        )
        db.add(v)
        await db.flush()
        for ext, title in (("m1", "PSN Card 5 EUR"), ("m2", "PSN Card 10 EUR"), ("m3", "PSN Card 10 EUR DE")):
            db.add(
                SupplierProduct(
                    supplier_id=k.id,
                    external_product_id=ext,
                    original_title=title,
                    product_id=old.id,
                    variant_id=v.id,
                )
            )
        await db.flush()
        preview = await amounts.plan(db, old)
        assert preview["splittable"] and preview["keeps"] == "10 EUR"
        res = await amounts.split(db, old)
        assert res["kept"]["title"] == "PSN Mixed 10 EUR"
        assert [c["title"] for c in res["created"]] == ["PSN Mixed 5 EUR"]
        new_id = uuid.UUID(res["created"][0]["id"])
        moved = (
            await db.execute(select(SupplierProduct).where(SupplierProduct.external_product_id == "m1"))
        ).scalar_one()
        assert moved.product_id == new_id and moved.variant_id != v.id
        with pytest.raises(AppError):
            await amounts.split(db, old)


def test_amounts_are_read_the_way_suppliers_write_them() -> None:
    from app.catalogue.amounts import key_part
    from app.catalogue.normalize import face_values, shared_value
    from app.publishing.titles import listing_title

    coins = "Minecraft Minecoins Pack - 1720 Coins AT CD Key"
    assert face_values([coins], "game_currency") == ["1720 Coins"]
    assert face_values(["Rewarble TikTok CAD 5 Gift Card"], "gift_card") == ["CAD 5"]
    assert face_values(["Sudden Strike 2 Gold"], "game_currency") == []
    assert key_part("CAD 5") == key_part("5 CAD") == "cad 5"
    assert shared_value([coins, "Minecraft Minecoins Pack"], "game_currency") == []
    title = listing_title(
        "Minecraft Minecoins Pack", "", "Austria", "Other", "key", "game_currency", ["1720 Coins"]
    )
    assert title == "Minecraft Minecoins Pack 1720 Coins (Austria)"


def test_games_with_a_number_or_bundled_currency_are_not_currency() -> None:
    from app.catalogue.normalize import is_game_currency

    for game in (
        "Red Dead Redemption 2 Gold PC Steam CD Key",
        "Grand Theft Auto V Premium & Great White Shark Card Bundle",
        "Fallout 76 US XBOX One CD Key",
    ):
        assert not is_game_currency(game), game
    for pack in (
        "Red Dead Redemption 2 Online - 25 Gold Bars XBOX One CD Key",
        "Grand Theft Auto Online - $600,000 Bull Shark Cash Card PC Activation Code",
        "Fallout 76 - 500 Atoms US XBOX One CD Key",
        "PUBG Mobile 600 + 60 UC",
    ):
        assert is_game_currency(pack), pack


async def test_a_game_marked_as_currency_gets_its_type_back_and_loses_its_currency_records() -> None:
    from app.catalogue import repair

    async with get_sessionmaker()() as db:
        k = await _kinguin(db)
        game = Product(
            canonical_title="Fallout 76",
            slug="fallout-76-x",
            match_key="fallout 76 x",
            product_type="game_currency",
        )
        db.add(game)
        await db.flush()
        v = ProductVariant(
            product_id=game.id, sku="OMG-FO-1", platform="Xbox One", region="Global", variant_key="y"
        )
        db.add(v)
        await db.flush()
        for ext, title in (("f1", "Fallout 76 XBOX One CD Key"), ("f2", "Fallout 76 - 500 Atoms XBOX One")):
            db.add(
                SupplierProduct(
                    supplier_id=k.id,
                    external_product_id=ext,
                    original_title=title,
                    product_id=game.id,
                    variant_id=v.id,
                )
            )
        await db.flush()
        res = await repair.repair(db, game)
        assert res is not None and res["becomes"] == "game" and res["moves"] == 1
        assert game.product_type == "game"
        atoms = (
            await db.execute(select(SupplierProduct).where(SupplierProduct.external_product_id == "f2"))
        ).scalar_one()
        assert atoms.product_id != game.id and atoms.variant_id != v.id
        assert await repair.repair(db, game) is None


async def test_amount_audit_runs() -> None:
    from app.catalogue import amount_audit

    async with get_sessionmaker()() as db:
        assert isinstance(await amount_audit.audit(db), dict)


def test_amounts_in_the_formats_the_supplier_uses() -> None:
    from app.catalogue.amounts import key_part
    from app.catalogue.normalize import face_values

    gift = {
        "Sheng Siong SGD 5 Gift Card SG": "SGD 5",
        "Twitch A$50 Gift Card AU": "A$50",
        "Teknosa ₺250 Gift Card TR": "₺250",
        "PlayStation Network Card ¥10000 JP": "¥10000",
        "iTunes 700 \u0440\u0443\u0431 RU Card": "700 \u0420\u0423\u0411",
        "GGHeaven.com 5$ Gift Card": "5$",
        "Razer Gold NZD$100 NZ": "NZD$100",
        "Deezer Premium 12 Months Subscription Voucher FR": "12 Months",
    }
    for title, value in gift.items():
        assert face_values([title], "gift_card") == [value], title
        assert key_part(value)
    currency = {
        "Grand Theft Auto Online - $1,500,000 Great White Shark Cash Card PC": "$1,500,000",
        "League of Legends BRL 20 Prepaid RP Card BR": "BRL 20",
        "PUBG - 1050 G-Coins PC Steam CD Key": "1050 G-Coins",
        "Overwatch 2 - 5000 (+700 Bonus) Coins DLC": "5000 Coins",
    }
    for title, value in currency.items():
        assert face_values([title], "game_currency") == [value], title
    assert face_values(["RoboCop 3 PC"], "gift_card") == []


def test_the_description_gives_the_amount_when_the_title_does_not() -> None:
    from app.catalogue.normalize import record_values, shared_value

    name = "Grand Theft Auto Online - Great White Shark Cash Card"
    one = "Get a $1,500,000 Cash Card for GTA Online."
    assert record_values(name, one, "game_currency") == ["$1,500,000"]
    assert record_values(name, "Cards of $250,000 and $1,500,000 exist.", "game_currency") == []
    assert record_values("Deezer Voucher", "Valid for 12 months.", "gift_card") == []
    assert record_values("PSN Card 10 EUR", "Costs $12.", "gift_card") == ["10 EUR"]
    assert shared_value([name], "game_currency", [one]) == ["$1,500,000"]
    assert record_values("Uber C$150 CA Gift Card", None, "gift_card") == ["C$150"]


async def test_bulk_fix_splits_drafts_and_leaves_real_currency_alone() -> None:
    from app.catalogue import bulk_fix
    from app.catalogue.normalize import looks_like_currency

    assert looks_like_currency("VALORANT C$50 CA CD Key")
    assert looks_like_currency("League of Legends Prepaid RP Card")
    assert not looks_like_currency("FIFA 21 EU EA App CD Key")
    assert not looks_like_currency("Sudden Strike 3 Gold PC Steam CD Key")
    async with get_sessionmaker()() as db:
        k = await _kinguin(db)
        mixed = Product(
            canonical_title="Soriana", slug="soriana-t", match_key="soriana t", product_type="gift_card"
        )
        db.add(mixed)
        await db.flush()
        v = ProductVariant(
            product_id=mixed.id, sku="OMG-SOR-1", platform="Other", region="Mexico", variant_key="z"
        )
        db.add(v)
        await db.flush()
        for ext, title in (("s1", "Soriana MXN 250 Gift Card"), ("s2", "Soriana MXN 500 Gift Card")):
            db.add(
                SupplierProduct(
                    supplier_id=k.id,
                    external_product_id=ext,
                    original_title=title,
                    product_id=mixed.id,
                    variant_id=v.id,
                )
            )
        await db.commit()
        preview = await bulk_fix.run(db, "split", False, 200, set())
        assert preview["eligible"] >= 1 and preview["done"] == 0
        done = await bulk_fix.run(db, "split", True, 200, set())
        assert done["done"] >= 1 and not done["failed"]
        assert (await bulk_fix.run(db, "split", False, 200, set()))["eligible"] == 0


def test_one_amount_however_it_is_written() -> None:
    from app.catalogue.amounts import key_part

    assert key_part("A$50") == key_part("AUD 50") == key_part("50 AUD") == "aud 50"
    assert key_part("C$150") == key_part("CAD 150")
    assert key_part("$1,000") == key_part("USD 1000")
    assert key_part("₺250") == key_part("250 TL") == key_part("TRY 250")
    assert key_part("25 Gold Bars") == "gold bars 25"


def test_virtual_currency_packs() -> None:
    from app.catalogue.normalize import face_values

    title = "WWE 2K24: 15,000 Virtual Currency Pack XBOX One CD Key"
    assert face_values([title], "game_currency") == ["15000 Virtual Currency"]
