<?php
/**
 * Google Merchant Center product feed, one per market:
 *   https://<store>/feeds/google/us.xml, /gb.xml (or /uk.xml), /au.xml ...
 * Prices are in the market's currency and every link opens the product in that market (?market=xx),
 * so the landing page shows the same price and currency as the feed.
 * A variant whose region (pa_region) cannot be activated in the country is left out of that country's feed.
 */

if (!defined('ABSPATH')) {
    exit;
}

final class OMG_Markets_Feed
{
    private const VAR = 'omg_feed';
    private const CACHE_TTL = HOUR_IN_SECONDS;
    /** After a product change the stored feed is rebuilt on the next request, but not more often than this. */
    private const MIN_AGE = 10 * MINUTE_IN_SECONDS;
    private const DIRTY = 'omg_feed_dirty_at';

    public static function init(): void
    {
        add_action('init', [__CLASS__, 'add_rewrite']);
        add_filter('query_vars', static fn ($v) => array_merge($v, [self::VAR]));
        add_action('template_redirect', [__CLASS__, 'serve'], 0);
        add_filter('redirect_canonical', static fn ($url) => get_query_var(self::VAR) ? false : $url);
        foreach (['woocommerce_update_product', 'woocommerce_new_product', 'woocommerce_delete_product', 'woocommerce_trash_product', 'woocommerce_update_product_variation', 'woocommerce_product_set_stock_status', 'woocommerce_variation_set_stock_status', 'omg_markets_rates_updated', 'update_option_' . OMG_Markets::OPTION] as $hook) {
            add_action($hook, [__CLASS__, 'flush']);
        }
    }

    public static function add_rewrite(): void
    {
        add_rewrite_rule('^feeds/google/([A-Za-z]{2})\.xml$', 'index.php?' . self::VAR . '=$matches[1]', 'top');
    }

    public static function url(string $cc): string
    {
        return home_url('/feeds/google/' . strtolower($cc) . '.xml');
    }

    /** A product or price changed: stored feeds are out of date (they are still served while being rebuilt). */
    public static function flush(): void
    {
        static $done = false;
        if (!$done) {
            $done = true;
            update_option(self::DIRTY, time(), false);
        }
    }

    private static function file(string $cc): string
    {
        $dir = wp_upload_dir(null, false)['basedir'] . '/omg-feeds';
        if (!is_dir($dir)) {
            wp_mkdir_p($dir);
        }
        return $dir . '/google-' . strtolower($cc) . '.xml';
    }

    /** Build one market's feed and store it. Only one build per market at a time. */
    private static function refresh(string $cc): ?string
    {
        $path = self::file($cc);
        $lock = fopen($path . '.lock', 'c');
        if (!$lock || !flock($lock, LOCK_EX | LOCK_NB)) {
            return null; // another request is building it
        }
        try {
            $xml = self::build($cc)['xml'];
            $tmp = $path . '.tmp';
            if (file_put_contents($tmp, $xml) !== false) {
                rename($tmp, $path);
            }
            return $xml;
        } finally {
            flock($lock, LOCK_UN);
            fclose($lock);
        }
    }

    public static function serve(): void
    {
        $code = get_query_var(self::VAR);
        if (!$code) {
            return;
        }
        $cc = OMG_Markets::normalise($code);
        if (!$cc) {
            status_header(404);
            header('Content-Type: text/plain; charset=UTF-8');
            echo 'No such market. Enabled markets: ' . implode(', ', array_map('strtolower', array_keys(OMG_Markets::enabled())));
            exit;
        }
        $path = self::file($cc);
        $fresh = isset($_GET['fresh']) && current_user_can('manage_woocommerce');
        $xml = !$fresh && is_readable($path) ? (string) file_get_contents($path) : '';
        $stale = false;
        if ($xml !== '') {
            $built = (int) filemtime($path);
            $age = time() - $built;
            $stale = $age > self::CACHE_TTL || ($age > self::MIN_AGE && (int) get_option(self::DIRTY, 0) > $built);
        } else {
            // First time (or an admin asked for a fresh one): build now.
            $xml = (string) (self::refresh($cc) ?? self::build($cc)['xml']);
        }
        nocache_headers();
        header('Content-Type: application/xml; charset=UTF-8');
        header('X-Robots-Tag: noindex, follow');
        header('Content-Length: ' . strlen($xml));
        echo $xml; // phpcs:ignore WordPress.Security.EscapeOutput -- built with esc() below
        if ($stale) {
            // Google gets the stored copy straight away; the new one is built after the response has gone.
            ignore_user_abort(true);
            if (function_exists('fastcgi_finish_request')) {
                fastcgi_finish_request();
            } elseif (function_exists('litespeed_finish_request')) {
                litespeed_finish_request();
            }
            self::refresh($cc);
        }
        exit;
    }

    private static function esc($s): string
    {
        return htmlspecialchars((string) $s, ENT_XML1 | ENT_QUOTES, 'UTF-8');
    }

    private static function money(float $v, string $cur): string
    {
        return number_format($v, OMG_Markets::decimals($cur), '.', '') . ' ' . $cur;
    }

    /** Which countries a region slug covers: ['*'] = everywhere, [] = none, null = not mapped. */
    private static function region_countries(string $slug): ?array
    {
        $map = OMG_Markets::settings()['regions'];
        if (!array_key_exists($slug, $map)) {
            return null;
        }
        $v = trim((string) $map[$slug]);
        if ($v === '*') {
            return ['*'];
        }
        return $v === '' ? [] : array_filter(array_map(static fn ($c) => strtoupper(trim($c)) === 'UK' ? 'GB' : strtoupper(trim($c)), explode(',', $v)));
    }

    /** @return true|string true if sellable in $cc, otherwise why not */
    private static function region_ok(array $slugs, string $cc)
    {
        if (!$slugs) {
            return true; // no region set
        }
        foreach ($slugs as $slug) {
            $c = self::region_countries($slug);
            if ($c === null) {
                return 'unmapped region "' . $slug . '"';
            }
            if (in_array('*', $c, true) || in_array($cc, $c, true)) {
                return true;
            }
        }
        return 'region not sold in ' . $cc;
    }

    private static function categories(WC_Product $p): array
    {
        $terms = get_the_terms($p->get_id(), 'product_cat');
        if (!$terms || is_wp_error($terms)) {
            return [[], ''];
        }
        $slugs = [];
        $best = '';
        foreach ($terms as $t) {
            $path = [];
            foreach (array_reverse(get_ancestors($t->term_id, 'product_cat', 'taxonomy')) as $aid) {
                $a = get_term($aid, 'product_cat');
                if ($a && !is_wp_error($a)) {
                    $slugs[] = $a->slug;
                    $path[] = html_entity_decode($a->name);
                }
            }
            $slugs[] = $t->slug;
            $path[] = html_entity_decode($t->name);
            $p_str = implode(' > ', $path);
            if (strlen($p_str) > strlen($best)) {
                $best = $p_str;
            }
        }
        return [array_values(array_unique($slugs)), $best];
    }

    private static function brand(WC_Product $p): string
    {
        foreach (['pa_publishers', 'product_brand'] as $tax) {
            if (taxonomy_exists($tax)) {
                $names = wc_get_product_terms($p->get_id(), $tax, ['fields' => 'names']);
                if ($names) {
                    return html_entity_decode($names[0]);
                }
            }
        }
        return '';
    }

    private static function description(WC_Product $p): string
    {
        $d = $p->get_description() ?: $p->get_short_description();
        $d = trim(preg_replace('/\s+/u', ' ', wp_strip_all_tags(strip_shortcodes($d))));
        if ($d === '') {
            $d = $p->get_name();
        }
        return function_exists('mb_substr') ? mb_substr($d, 0, 5000) : substr($d, 0, 5000);
    }

    /** @return array{xml:string, items:int, skipped:array<string,int>} */
    public static function build(string $cc): array
    {
        OMG_Markets::force($cc);
        $cur = OMG_Markets::currency($cc);
        $items = [];
        $skipped = [];
        $skip = static function (string $why) use (&$skipped): void {
            $skipped[$why] = ($skipped[$why] ?? 0) + 1;
        };

        $ids = wc_get_products(['status' => 'publish', 'limit' => -1, 'type' => ['simple', 'variable'], 'return' => 'ids']);
        foreach ($ids as $id) {
            $parent = wc_get_product($id);
            if (!$parent || $parent->get_catalog_visibility() === 'hidden' || post_password_required($id)) {
                $skip('hidden');
                continue;
            }
            [$cat_slugs, $cat_path] = self::categories($parent);
            $gpc = '';
            foreach (OMG_Markets::settings()['gpc'] as $slug => $gid) {
                if ($gid !== '' && in_array($slug, $cat_slugs, true)) {
                    $gpc = (string) $gid;
                    break;
                }
            }
            // Merchant Center only data (set in the OS, stored by omg-ops.php) wins over the website's text.
            $gmc = class_exists('OMG_Ops') ? OMG_Ops::merchant_of($id) : [];
            if (!empty($gmc['exclude'])) {
                $skip('excluded from Merchant Center');
                continue;
            }
            $base = [
                'gmc' => $gmc,
                'brand' => $gmc['brand'] ?? self::brand($parent),
                'cat_path' => $cat_path,
                'gpc' => $gpc,
                'gallery' => array_slice(array_filter(array_map(static fn ($i) => wp_get_attachment_image_url($i, 'full'), $parent->get_gallery_image_ids())), 0, 10),
                'parent_regions' => wc_get_product_terms($id, 'pa_region', ['fields' => 'slugs']),
            ];
            if ($parent->is_type('variable')) {
                foreach ($parent->get_children() as $vid) {
                    $v = wc_get_product($vid);
                    if (!$v || $v->get_status() !== 'publish') {
                        $skip('variant not published');
                        continue;
                    }
                    $attrs = $v->get_attributes();
                    $regions = !empty($attrs['pa_region']) ? [$attrs['pa_region']] : $base['parent_regions'];
                    $item = self::item($v, $parent, $base, $regions, $cc, $cur, $skip);
                    if ($item) {
                        $items[] = $item;
                    }
                }
            } else {
                $item = self::item($parent, null, $base, $base['parent_regions'], $cc, $cur, $skip);
                if ($item) {
                    $items[] = $item;
                }
            }
        }
        OMG_Markets::force(null);

        $title = get_bloginfo('name') . ' – ' . OMG_Markets::country_name($cc) . ' (' . $cur . ')';
        $out = '<?xml version="1.0" encoding="UTF-8"?>' . "\n"
            . '<rss version="2.0" xmlns:g="http://base.google.com/ns/1.0"><channel>' . "\n"
            . '<title>' . self::esc($title) . '</title><link>' . self::esc(home_url('/')) . '</link>'
            . '<description>' . self::esc('Products for ' . OMG_Markets::country_name($cc) . ', priced in ' . $cur . '. Generated ' . gmdate('c') . '.') . '</description>' . "\n";
        foreach ($items as $it) {
            $out .= '<item>';
            foreach ($it as $tag => $val) {
                foreach ((array) $val as $one) {
                    $out .= $tag === 'g:shipping'
                        ? '<g:shipping><g:country>' . self::esc($one[0]) . '</g:country><g:price>' . self::esc($one[1]) . '</g:price></g:shipping>'
                        : '<' . $tag . '>' . self::esc($one) . '</' . $tag . '>';
                }
            }
            $out .= "</item>\n";
        }
        $out .= '</channel></rss>' . "\n";

        return ['xml' => $out, 'items' => count($items), 'skipped' => $skipped];
    }

    /** Shipping price the store charges a country: 0 when its zone offers free shipping without conditions,
     *  else the lowest flat rate converted to the market, else null (say nothing). */
    private static function shipping_rate(string $cc, float $base_price): ?float
    {
        static $memo = [];
        $key = $cc . '|' . $base_price;
        if (array_key_exists($key, $memo)) {
            return $memo[$key];
        }
        if (!class_exists('WC_Shipping_Zones')) {
            return $memo[$key] = null;
        }
        $zone = WC_Shipping_Zones::get_zone_matching_package(['destination' => ['country' => $cc, 'state' => '', 'postcode' => '', 'city' => '']]);
        $flat = null;
        foreach ($zone->get_shipping_methods(true) as $method) {
            $needs = (string) ($method->requires ?? '');
            // Free outright, or free from an order value this one item already reaches (store currency).
            if ($method->id === 'free_shipping' && ($needs === '' || ($needs === 'min_amount' && $base_price >= (float) $method->min_amount))) {
                return $memo[$key] = 0.0;
            }
            if ($method->id === 'flat_rate' && is_numeric($method->get_option('cost'))) {
                $cost = OMG_Markets::convert($method->get_option('cost'), $cc);
                if ($cost !== null) {
                    $flat = $flat === null ? $cost : min($flat, $cost);
                }
            }
        }
        return $memo[$key] = $flat;
    }

    /** 'hardware' or 'accessory' for physical goods, else ''. */
    private static function physical(int $product_id): string
    {
        return class_exists('OMG_SEO') ? (string) OMG_SEO::physical($product_id) : '';
    }

    /** What one item is: name, platform, region, edition and product type ('hardware'/'accessory' when physical). */
    private static function facts(WC_Product $p, ?WC_Product $parent): array
    {
        $name = html_entity_decode(wp_strip_all_tags($parent ? $parent->get_name() : $p->get_name()), ENT_QUOTES);
        $attr = static function (WC_Product $x, string $key): string {
            foreach (['pa_' . $key, $key, ucfirst($key)] as $k) {
                $v = trim((string) $x->get_attribute($k));
                if ($v !== '') {
                    return html_entity_decode(wp_strip_all_tags($v), ENT_QUOTES);
                }
            }
            return '';
        };
        $platform = $attr($p, 'platform') ?: ($parent ? $attr($parent, 'platform') : '');
        $region = $attr($p, 'region') ?: ($parent ? $attr($parent, 'region') : '');
        $edition = $attr($p, 'edition');
        if (str_contains($platform, ',')) {
            $platform = ''; // the parent lists several platforms: not one item's platform
        }
        if (str_contains($region, ',')) {
            $region = '';
        }
        $type = (string) get_post_meta($parent ? $parent->get_id() : $p->get_id(), '_omg_product_type', true);
        $physical = self::physical($parent ? $parent->get_id() : $p->get_id());
        if ($physical !== '') {
            $type = $physical; // hardware and accessories: no key wording
        } elseif (function_exists('omg_is_currency') && omg_is_currency($parent ? $parent->get_id() : $p->get_id())) {
            $type = 'game_currency';
        }
        if (strcasecmp($attr($p, 'type'), 'Gift') === 0) {
            $type = 'gift_link'; // a store gift link (e.g. Steam gift), not a key
        }
        return compact('name', 'platform', 'region', 'edition', 'type');
    }

    /** Gift cards and game currency whose brand is the card or game itself. */
    private static function card_brand(string $name): string
    {
        foreach (['PlayStation', 'PSN' => 'PlayStation', 'Xbox', 'Nintendo', 'Steam', 'Roblox', 'TikTok', 'Apple', 'iTunes' => 'Apple', 'Google Play', 'Amazon', 'Razer', 'Netflix', 'Spotify', 'Uber', 'Fortnite' => 'Epic Games', 'Minecraft' => 'Mojang', 'Valorant' => 'Riot Games', 'League of Legends' => 'Riot Games'] as $word => $brand) {
            $word = is_int($word) ? $brand : $word;
            if (preg_match('/\b' . preg_quote($word, '/') . '\b/i', $name)) {
                return $brand;
            }
        }
        return '';
    }

    private static function product_type(string $type, string $cat_path): string
    {
        if (in_array($type, ['hardware', 'accessory'], true)) {
            return $cat_path;
        }
        if ($type === 'gift_card') {
            return 'Gift Cards';
        }
        if ($type === 'game_currency') {
            return 'Game Currency';
        }
        if ($type === 'game_account') {
            return 'Game Accounts';
        }
        if ($type === 'software') {
            return 'Software';
        }
        // Games and their add-ons: "Game Keys", keeping the genre when the category has one.
        return str_starts_with($cat_path, 'Game Keys >') ? $cat_path : 'Game Keys';
    }

    /**
     * Merchant Center description written from the listing's facts (what it is, device, store, region, delivery),
     * followed by the website's own text about the product when it has real text.
     */
    private static function merchant_description(array $f, string $title, string $website_html): string
    {
        $type = $f['type'] ?: 'game';
        $devices = [];
        $store = '';
        if ($f['platform'] !== '') {
            $devices = function_exists('omg_title_devices') ? omg_title_devices($f['platform']) : $f['platform'];
            $store = function_exists('omg_title_store') ? omg_title_store($f['platform']) : '';
        }
        $devices = is_string($devices) ? $devices : '';
        $for = $devices !== '' ? ' for ' . $devices : '';
        $name = trim((string) preg_replace('/\s+-\s+(Digital Key|Gift Card|Account|DLC Key|Subscription|Gift)$/i', '', $title));
        // The title ends "(Region) (Device) - Store": said once each, in the sentences below.
        $name = trim((string) preg_replace('/\s+-\s+(Steam|PSN|Xbox Live|Nintendo eShop|Epic Games|GOG|EA App|Ubisoft Connect|Battle\.net|Rockstar|Microsoft Store)$/i', '', $name));
        $name = trim((string) preg_replace('/(\s+\([^()]*\))+$/', '', $name)) ?: $title;

        $what = [
            'game' => "$name is a digital game key$for.",
            'dlc' => "$name is downloadable content (DLC)$for, sent as a digital key. The base game is needed to use it.",
            'software' => "$name is a digital software licence key$for.",
            'subscription' => "$name is a digital subscription code$for.",
            'gift_card' => "$name is a digital gift card code, redeemed on your own account.",
            'game_currency' => "$name is in-game currency$for.",
            'game_account' => "$name is a game account$for. You receive the account login details, not an activation key.",
            'gift_link' => "$name is sent as a $store gift, not an activation key.",
        ][$type] ?? "$name is a digital product$for.";
        $lines = [preg_replace('/\s{2,}/', ' ', $what)];
        if ($f['edition'] !== '' && strcasecmp($f['edition'], 'Standard') !== 0) {
            $lines[] = 'Edition: ' . $f['edition'] . '.';
        }
        if ($store !== '' && $type !== 'gift_card') {
            $lines[] = 'Platform: ' . $store . ($devices !== '' ? ' (' . $devices . ')' : '') . '.';
        }
        if (in_array(strtolower($f['region']), ['global', 'worldwide'], true)) {
            $lines[] = 'Region: ' . $f['region'] . '.';
        } elseif ($f['region'] !== '' && strcasecmp($f['region'], 'Any') !== 0) {
            $lines[] = 'Region: ' . $f['region'] . '. Check that your account matches this region before you buy.';
        }
        $lines[] = 'Delivered online with your OMGGamer order. No disc or physical item is shipped.';

        // Headings ("What You Get") read as broken sentences once the tags are gone.
        $about = (string) preg_replace('#<h[1-6][^>]*>.*?</h[1-6]>#is', ' ', $website_html);
        $about = trim((string) preg_replace('/\s+/u', ' ', html_entity_decode(wp_strip_all_tags(strip_shortcodes($about)), ENT_QUOTES)));
        if (strlen($about) > 200) {
            $lines[] = $about;
        } elseif (in_array($type, ['game', 'dlc', 'software', 'game_currency'], true)) {
            $redeem = [
                'Steam' => 'To activate: in Steam, open the Games menu, choose Activate a Product on Steam and enter the key.',
                'PSN' => 'To activate: in PlayStation Store, choose Redeem Codes and enter the code.',
                'Xbox Live' => 'To activate: in Microsoft Store on your Xbox, choose Redeem and enter the code.',
                'Nintendo eShop' => 'To activate: in Nintendo eShop, choose Enter Code and type the code.',
            ][$store] ?? '';
            if ($redeem !== '') {
                $lines[] = $redeem;
            }
        }
        $d = implode(' ', $lines);
        return function_exists('mb_substr') ? mb_substr($d, 0, 5000) : substr($d, 0, 5000);
    }

    /**
     * Shopping title, same structure as the product page: "Hollow Knight: Silksong (Americas) (Nintendo Switch) -
     * Nintendo eShop - Digital Key" (omg-titles.php); at most 150 characters.
     */
    private static function title(WC_Product $p, ?WC_Product $parent): string
    {
        ['name' => $name, 'platform' => $platform, 'region' => $region, 'edition' => $edition, 'type' => $type] = self::facts($p, $parent);
        if (function_exists('omg_listing_title')) {
            // Same structure as the product page title, without "Buy" (promotional text is not allowed in Shopping).
            $t = omg_listing_title($name, $platform !== '' ? [$platform] : [], $region !== '' ? [$region] : [], $type ?: 'game', $edition, false);
            return function_exists('mb_substr') ? mb_substr($t, 0, 150) : substr($t, 0, 150);
        }
        $what = ['game_account' => 'Account', 'gift_card' => 'Gift Card', 'game_currency' => '', 'dlc' => 'DLC Key', 'subscription' => 'Subscription', 'software' => 'Key', 'game' => 'Key'][$type] ?? 'Key';
        // A per-platform listing is already named "Game (Platform)": do not say the platform twice.
        if ($platform !== '' && stripos($name, $platform) !== false) {
            $name = trim((string) preg_replace('/\s*\(' . preg_quote($platform, '/') . '\)\s*$/i', '', $name));
        }
        $t = $name;
        if ($edition !== '' && strcasecmp($edition, 'Standard') !== 0 && stripos($name, $edition) === false) {
            $t .= ' ' . $edition;
        }
        $tail = trim(($platform !== '' ? $platform . ' ' : '') . $what);
        if ($tail !== '') {
            $t .= ' – ' . $tail;
        }
        if ($region !== '' && strcasecmp($region, 'Any') !== 0) {
            $t .= ' – ' . $region;
        }
        return function_exists('mb_substr') ? mb_substr($t, 0, 150) : substr($t, 0, 150);
    }

    /** A title typed for Merchant Center (on the variant, else on the game) replaces the generated one. */
    private static function merchant_title(WC_Product $p, ?WC_Product $parent, array $gmc): string
    {
        $own = class_exists('OMG_Ops') && $parent ? (string) ($p->get_meta('_omg_gmc_title') ?: '') : '';
        $t = $own ?: ($gmc['title'] ?? '');
        if ($t !== '') {
            return function_exists('mb_substr') ? mb_substr($t, 0, 150) : substr($t, 0, 150);
        }
        return self::title($p, $parent);
    }

    private static function item(WC_Product $p, ?WC_Product $parent, array $base, array $regions, string $cc, string $cur, callable $skip): ?array
    {
        $ok = self::region_ok($regions, $cc);
        if ($ok !== true) {
            $skip($ok);
            return null;
        }
        if (!$p->is_purchasable()) {
            $skip('not purchasable');
            return null;
        }
        $regular = $p->get_regular_price();
        $price = $p->get_price();
        $regular = $regular !== '' ? (float) $regular : (float) $price;
        if ($regular <= 0) {
            $skip('no price');
            return null;
        }
        $img_id = $p->get_image_id() ?: ($parent ? $parent->get_image_id() : 0);
        $img = $img_id ? wp_get_attachment_image_url($img_id, 'full') : '';
        if (!$img) {
            $skip('no image');
            return null;
        }
        $id = $p->get_sku() ?: (string) $p->get_id();
        $gmc = $base['gmc'];
        $facts = self::facts($p, $parent);
        if (get_post_meta($parent ? $parent->get_id() : $p->get_id(), '_omg_product_type', true) === '' && $facts['type'] === '' && stripos($base['cat_path'], 'gift card') !== false) {
            $facts['type'] = 'gift_card'; // added by hand, without a product type
        }
        $type = $facts['type'];
        $title = self::merchant_title($p, $parent, $gmc);
        $physical = in_array($type, ['hardware', 'accessory'], true);
        $description = $gmc['description'] ?? ($physical
            ? self::description($parent ?: $p)
            : self::merchant_description($facts, $title, (string) (($parent ?: $p)->get_description() ?: ($parent ?: $p)->get_short_description())));
        $brand = $base['brand'] !== '' || !in_array($type, ['gift_card', 'game_currency'], true) ? $base['brand'] : self::card_brand($facts['name']);
        // Every digital item is video game software to Google; gift cards keep their own category.
        $gpc = $gmc['gpc'] ?? ($physical || $type === 'gift_card' ? $base['gpc'] : '1279');
        $product_type = $gmc['product_type'] ?? self::product_type($type, $base['cat_path']);
        $item = [
            'g:id' => substr($id, 0, 50),
            'g:title' => $title,
            'g:description' => $description,
            'g:link' => add_query_arg('market', strtolower($cc), $p->get_permalink()),
            'g:image_link' => $img,
        ];
        if ($base['gallery']) {
            $item['g:additional_image_link'] = $base['gallery'];
        }
        // Pre-orders (deposit while no supplier has stock) stay out of stock for Google: no release date to give.
        $item['g:availability'] = $p->is_in_stock() && $p->get_meta('_omg_preorder') !== '1' ? 'in_stock' : 'out_of_stock';
        $item['g:price'] = self::money($regular, $cur);
        if ($p->is_on_sale() && $p->get_sale_price() !== '' && (float) $p->get_sale_price() < $regular) {
            $item['g:sale_price'] = self::money((float) $p->get_sale_price(), $cur);
            $from = $p->get_date_on_sale_from();
            $to = $p->get_date_on_sale_to();
            if ($from && $to) {
                $item['g:sale_price_effective_date'] = $from->format('c') . '/' . $to->format('c');
            }
        }
        $item['g:condition'] = 'new';
        if ($parent) {
            $item['g:item_group_id'] = substr($parent->get_sku() ?: (string) $parent->get_id(), 0, 50);
        }
        if ($brand !== '') {
            $item['g:brand'] = $brand;
        }
        $gtin = method_exists($p, 'get_global_unique_id') ? $p->get_global_unique_id() : '';
        if ($gtin) {
            $item['g:gtin'] = $gtin;
        } else {
            $item['g:identifier_exists'] = 'no';
        }
        if ($gpc !== '') {
            $item['g:google_product_category'] = $gpc;
        }
        if ($product_type !== '') {
            $item['g:product_type'] = $product_type;
        }
        if (self::physical($parent ? $parent->get_id() : $p->get_id()) !== '') {
            // Physical goods: the same rate the checkout offers for that country.
            $rate = self::shipping_rate($cc, (float) $p->get_price('edit'));
            if ($rate !== null) {
                $item['g:shipping'] = [[$cc, self::money($rate, $cur)]];
            }
        } elseif ($p->is_virtual() || $p->is_downloadable()) {
            // Delivered digitally: no shipping charge.
            $item['g:shipping'] = [[$cc, self::money(0, $cur)]];
        }
        return $item;
    }
}
