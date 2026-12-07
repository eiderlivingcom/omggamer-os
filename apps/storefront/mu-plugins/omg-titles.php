<?php
/**
 * Plugin Name: OMGGamer listing titles
 * Description: One title structure for product pages and the Google Merchant feed, as the big key stores use:
 *              "Buy {Game} ({Region}) ({Devices}) - {Platform} - Digital Key", e.g.
 *              "Buy Hollow Knight: Silksong (Global) (PC) - Steam - Digital Key". No prices in titles.
 * Version: 1.3.0
 */

if (!defined('ABSPATH')) {
    exit;
}

/** Devices a platform's keys run on. */
function omg_title_devices(string $platform): string
{
    $p = strtolower(trim($platform));
    $map = [
        'steam' => 'PC', 'epic games' => 'PC', 'epic' => 'PC', 'gog' => 'PC', 'gog.com' => 'PC', 'ea app' => 'PC',
        'origin' => 'PC', 'ubisoft connect' => 'PC', 'uplay' => 'PC', 'ubisoft' => 'PC', 'battle.net' => 'PC',
        'rockstar' => 'PC', 'rockstar games' => 'PC', 'rockstar games launcher' => 'PC', 'pc' => 'PC', 'windows' => 'PC', 'microsoft store' => 'PC',
        'ms store' => 'PC', 'ms store (pc)' => 'PC', 'mac' => 'Mac',
        'xbox one' => 'Xbox One', 'xbox series x|s' => 'Xbox Series X|S', 'xbox series' => 'Xbox Series X|S',
        'xbox' => 'Xbox One / Xbox Series X|S', 'xbox live' => 'Xbox One / Xbox Series X|S',
        'playstation 4' => 'PS4', 'ps4' => 'PS4', 'playstation 5' => 'PS5', 'ps5' => 'PS5',
        'playstation' => 'PS4 / PS5', 'psn' => 'PS4 / PS5', 'playstation network' => 'PS4 / PS5',
        'nintendo switch' => 'Nintendo Switch', 'switch' => 'Nintendo Switch', 'nintendo' => 'Nintendo Switch',
        'nintendo switch 2' => 'Nintendo Switch 2', 'android' => 'Android', 'ios' => 'iOS', 'meta quest' => 'Meta Quest',
    ];
    return $map[$p] ?? trim($platform);
}

/** The platform (store / network) a key activates on; '' for plain PC. */
function omg_title_store(string $platform): string
{
    $p = strtolower(trim($platform));
    if ($p === '' || in_array($p, ['pc', 'windows', 'mac', 'other', 'any'], true)) {
        return '';
    }
    if (str_starts_with($p, 'xbox')) {
        return 'Xbox Live';
    }
    if (str_starts_with($p, 'playstation') || str_starts_with($p, 'ps') ) {
        return 'PSN';
    }
    if (str_contains($p, 'nintendo') || $p === 'switch') {
        return 'Nintendo eShop';
    }
    $map = [
        'steam' => 'Steam', 'epic games' => 'Epic Games', 'epic' => 'Epic Games', 'gog' => 'GOG', 'gog.com' => 'GOG',
        'ea app' => 'EA App', 'origin' => 'EA App', 'ubisoft connect' => 'Ubisoft Connect', 'uplay' => 'Ubisoft Connect',
        'ubisoft' => 'Ubisoft Connect', 'battle.net' => 'Battle.net', 'rockstar' => 'Rockstar',
        'rockstar games' => 'Rockstar', 'rockstar games launcher' => 'Rockstar', 'microsoft store' => 'Microsoft Store', 'ms store' => 'Microsoft Store',
        'ms store (pc)' => 'Microsoft Store',
    ];
    return $map[$p] ?? trim($platform);
}

/** Game currency (Robux, V-Bucks, coins...): OS product type, the currency / top-up category, or amount options. */
function omg_is_currency(int $product_id): bool
{
    static $memo = [];
    if (isset($memo[$product_id])) {
        return $memo[$product_id];
    }
    $type = (string) get_post_meta($product_id, '_omg_product_type', true);
    if ($type !== '') {
        return $memo[$product_id] = $type === 'game_currency';
    }
    foreach (wp_get_post_terms($product_id, 'product_cat', ['fields' => 'slugs']) ?: [] as $slug) {
        if (is_string($slug) && preg_match('/currenc|top-?up|robux|v-?bucks|coins/', $slug)) {
            return $memo[$product_id] = true;
        }
    }
    $p = function_exists('wc_get_product') ? wc_get_product($product_id) : null;
    if ($p && $p->is_type('variable')) {
        foreach (array_keys($p->get_variation_attributes()) as $attr) {
            if (preg_match('/(quantity|amount|denomination|value)$/i', (string) $attr)) {
                return $memo[$product_id] = true;
            }
        }
    }
    return $memo[$product_id] = false;
}

/**
 * @param string[] $platforms platform names the listing (or item) has
 * @param string[] $regions   region names; one region is shown, several are left out
 * @param string   $type      OMGGamer product type (game, dlc, game_account, gift_card...)
 */
function omg_listing_title(string $name, array $platforms, array $regions, string $type = 'game', string $edition = '', bool $buy = true): string
{
    $name = trim(html_entity_decode(wp_strip_all_tags($name), ENT_QUOTES));
    // A name that already carries a full listing suffix ("Game (Global) (PC) - Steam - Digital Key ...", e.g. an
    // AI-written title) is cut back to the game: region, device, platform and type are added once, below.
    $cut = trim((string) preg_replace('/\s*\([^()]*\)\s*\((?:PC|Mac|Xbox[^()]*|PS[45][^()]*|Nintendo[^()]*|Android|iOS)\)\s*[-\x{2013}\x{2014}].*$/u', '', $name));
    if ($cut !== '' && $platforms) {
        $name = $cut;
    }
    $platforms = array_values(array_unique(array_filter(array_map('trim', $platforms))));
    $regions = array_values(array_unique(array_filter(array_map('trim', $regions), static fn ($r) => strcasecmp($r, 'Any') !== 0)));
    // Separate listings are named "Game (Region) (Platform) Gift": each is said once, further on.
    $name = trim((string) preg_replace('/\s+(Gift|Account|Access)$/i', '', $name));
    // What it is is said at the end ("- Digital Key", "- Top-up"): not in the name too.
    $name = trim((string) preg_replace('/\s*[-\x{2013}\x{2014}]\s*(digital key|cd key|key|top-?up|gift card)$/iu', '', $name));
    $name = trim((string) preg_replace('/\s+[\x{2013}\x{2014}]\s+/u', ' ', $name));
    // "... PC Steam CD Key" or "... (PS5) Digital Key (AU)" inside the name: the ending already says it is a key.
    // Mystery / random keys are left alone, since there the words say what is being sold.
    if (in_array($type, ['game', 'dlc', 'software'], true) && !preg_match('/\b(mystery|random)\b/i', $name)) {
        $on = 'PC|Steam|Rockstar|Epic Games|EA App|Origin|Ubisoft Connect|Uplay|GOG|Battle\.net|PS4\/PS5|PS4|PS5|Xbox One|Xbox Series X\|S|Nintendo Switch';
        $short = trim((string) preg_replace('/(?:\s+(?:' . $on . '))*\s+(?:Digital Download )?(?:CD[ -]?Key|Digital Key|Digital Code)\b/i', '', $name));
        $name = $short !== '' ? $short : $name;
    }
    foreach (array_merge($platforms, $regions) as $part) {
        $name = trim((string) preg_replace('/\s*\(' . preg_quote($part, '/') . '\)\s*$/i', '', $name));
    }
    foreach ($platforms as $pl) {
        $name = trim((string) preg_replace('/\s*\(' . preg_quote($pl, '/') . '\)\s*$/i', '', $name));
    }
    $t = $name;
    if ($edition !== '' && strcasecmp($edition, 'Standard') !== 0 && stripos($name, $edition) === false) {
        $t .= ' ' . $edition;
    }
    if (count($regions) === 1) {
        $t .= ' (' . $regions[0] . ')';
    }
    // Gift cards, game currency and software: "Steam Gift Card $20 (United States)", "Fortnite 1,000 V-Bucks (Global)",
    // "Microsoft Office 2021 Professional Plus (Global) - Digital Key". No device or store; same as the OS (titles.py).
    if ($type === 'game_currency') {
        return ($buy ? 'Buy ' : '') . $t;
    }
    if ($type === 'gift_card') {
        $t .= preg_match('/gift\s*card/i', $name) ? '' : ' - Gift Card';
        return ($buy ? 'Buy ' : '') . $t;
    }
    if ($type === 'software') {
        $mac = in_array('Mac', array_map('omg_title_devices', $platforms), true) ? ' (Mac)' : '';
        return ($buy ? 'Buy ' : '') . $t . $mac . ' - Digital Key';
    }
    $devices = [];
    foreach (array_slice($platforms, 0, 4) as $pl) {
        foreach (explode(' / ', omg_title_devices($pl)) as $d) {
            $devices[$d] = true;
        }
    }
    if ($devices) {
        $t .= ' (' . implode(' / ', array_keys($devices)) . ')';
    }
    $store = count($platforms) === 1 ? omg_title_store($platforms[0]) : '';
    if ($store !== '') {
        $t .= ' - ' . $store;
    }
    // Hardware and accessories are physical goods: no "- Digital Key" (or any key wording) at the end.
    if (!in_array($type, ['hardware', 'accessory'], true)) {
        $what = [
            'game_account' => 'Account', 'gift_card' => 'Gift Card', 'game_currency' => '', 'dlc' => 'DLC Key',
            'subscription' => 'Subscription', 'software' => 'Digital Key', 'game' => 'Digital Key', 'gift_link' => 'Gift',
        ][$type] ?? 'Digital Key';
        if ($what !== '') { // currency: no "Top-up" wording in titles
            $t .= ' - ' . $what;
        }
    }
    return ($buy ? 'Buy ' : '') . $t;
}
