"""Separate listings are named from the game and their own options, never from AI copy."""

from app.publishing import titles
from app.publishing.runner import game_keyword

AI = "Red Dead Redemption 2 Ultimate Edition (Global) (PC) - Rockstar Games - Digital Key"


def test_only_the_listings_own_options_are_written() -> None:
    t = titles.listing_title
    assert t("Red Dead Redemption 2", "", "Global", "Xbox One", "key", "game") == (
        "Red Dead Redemption 2 (Global) (Xbox One) - Xbox Live - Digital Key"
    )
    assert t("Red Dead Redemption 2", "Special Edition", "United States", "Xbox One", "key", "game") == (
        "Red Dead Redemption 2 Special Edition (United States) (Xbox One) - Xbox Live - Digital Key"
    )
    assert t("Red Dead Redemption 2", "", "Germany", "Steam", "gift", "game") == (
        "Red Dead Redemption 2 (Germany) (PC) - Steam - Gift"
    )
    assert t("Red Dead Redemption 2", "", "Rest of the World", "Rockstar Games", "key", "game") == (
        "Red Dead Redemption 2 (Rest of the World) (PC) - Rockstar - Digital Key"
    )
    assert t("Red Dead Redemption 2", "", "Europe", "Other", "key", "game") == (
        "Red Dead Redemption 2 (Europe) - Digital Key"
    )


def test_a_suffix_already_in_the_title_is_removed() -> None:
    assert titles.game_name(AI) == "Red Dead Redemption 2 Ultimate Edition"
    assert titles.game_name("Hollow Knight: Silksong") == "Hollow Knight: Silksong"
    assert game_keyword("Red Dead Redemption 2", "Steam") == "red dead redemption 2 pc"
    assert game_keyword("Red Dead Redemption 2", "Xbox One") == "red dead redemption 2 xbox one"


def test_currency_titles_have_no_top_up_wording() -> None:
    assert titles.listing_title("Roblox 200 Robux", "", "Global", "PC", "key", "game_currency") == (
        "Roblox 200 Robux (Global)"
    )


def test_gift_card_and_software_titles() -> None:
    t = titles.listing_title
    assert t("Steam Gift Card $20", "", "United States", "Steam", "gift_card", "gift_card") == (
        "Steam Gift Card $20 (United States)"
    )
    assert t("Xbox $25", "", "United States", "Xbox", "gift_card", "gift_card") == (
        "Xbox $25 (United States) - Gift Card"
    )
    assert t("Microsoft Office 2021 Professional Plus", "", "Global", "PC", "key", "software") == (
        "Microsoft Office 2021 Professional Plus (Global) - Digital Key"
    )
    assert t("Final Cut", "", "Global", "Mac", "key", "software") == "Final Cut (Global) (Mac) - Digital Key"


def test_no_top_up_in_any_title() -> None:
    assert titles.no_top_up("Roblox 200 Robux (Global) - Top-up") == "Roblox 200 Robux (Global)"
    assert titles.no_top_up("Fortnite V-Bucks Top Up (Europe) (PC)") == "Fortnite V-Bucks (Europe) (PC)"
    assert titles.no_top_up("Valorant Points | TopUp") == "Valorant Points"
    assert titles.no_top_up("Stop Upton Abbey") == "Stop Upton Abbey"


def test_gift_card_amount_comes_from_the_supplier_titles() -> None:
    from app.catalogue.normalize import denominations

    assert denominations(["PlayStation Network Card £15 (UK)", "Steam 20 EUR"]) == ["£15", "20 EUR"]
    assert denominations(["Steam Gift Card 20 eur"]) == ["20 EUR"]
    t = titles.listing_title
    assert t(
        "PlayStation Network Card", "", "United Kingdom", "PlayStation 3", "gift_card", "gift_card", ["£15"]
    ) == ("PlayStation Network Card £15 (United Kingdom) - Gift Card")
    # Already in the name, or several values: left alone.
    assert t("Steam Gift Card $20", "", "Global", "Steam", "gift_card", "gift_card", ["$20"]) == (
        "Steam Gift Card $20 (Global)"
    )
    assert t("PlayStation Network Card", "", "Global", "PS4", "gift_card", "gift_card", ["£15", "£25"]) == (
        "PlayStation Network Card (Global) - Gift Card"
    )
