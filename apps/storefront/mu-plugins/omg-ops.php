<?php
/**
 * Plugin Name: OMGGamer operations (search keywords, listing audit, merchant data)
 * Description: Three things the OS (os.omggamer.com) reads and writes through signed requests, the same signature as
 *              the Catalogue Connector (X-OMG-Timestamp, X-OMG-Signature, secret omg_connector_secret):
 *              1. Every storefront search is counted (term, how often, how many products it found) so staff can
 *                 download the keywords and the OS deletes what it downloaded.
 *              2. /omg/v1/ops/audit gives the facts of published listings (specification rows, images, price, text...)
 *                 that the OS checks 24x7 against its own rules.
 *              3. /omg/v1/ops/merchant stores Google Merchant Center only data per product (title, description,
 *                 brand, type, category, exclude); the Merchant feed uses it instead of the website text.
 * Version: 1.0.0
 */

if (!defined('ABSPATH')) {
    exit;
}

final class OMG_Ops
{
    private const DB_VERSION = '1';
    private const TABLE = 'omg_search_terms';
    private const MAX_ROWS = 20000;
    private const BOTS = '/bot|crawl|spider|slurp|bing|semrush|ahrefs|mj12|dotbot|petal|yandex|baidu|bytespider|facebookexternalhit|python|curl|wget|httpclient|headless|monitor|uptime|preview/i';
    public const MERCHANT_FIELDS = ['title', 'description', 'brand', 'product_type', 'gpc', 'exclude'];

    public static function init(): void
    {
        add_action('init', [__CLASS__, 'install']);
        add_action('template_redirect', [__CLASS__, 'log_search'], 5);
        add_action('rest_api_init', [__CLASS__, 'routes']);
    }

    private static function table(): string
    {
        global $wpdb;
        return $wpdb->prefix . self::TABLE;
    }

    public static function install(): void
    {
        if (get_option('omg_ops_db') === self::DB_VERSION) {
            return;
        }
        global $wpdb;
        require_once ABSPATH . 'wp-admin/includes/upgrade.php';
        $t = self::table();
        dbDelta("CREATE TABLE $t (
            id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
            term VARCHAR(100) NOT NULL,
            hits INT UNSIGNED NOT NULL DEFAULT 1,
            results INT UNSIGNED NOT NULL DEFAULT 0,
            first_seen DATETIME NOT NULL,
            last_seen DATETIME NOT NULL,
            PRIMARY KEY  (id),
            UNIQUE KEY term (term),
            KEY last_seen (last_seen)
        ) {$wpdb->get_charset_collate()};");
        update_option('omg_ops_db', self::DB_VERSION, false);
    }

    /* ---------------------------------------------------------------- 1. search keywords */

    public static function log_search(): void
    {
        if (is_admin() || !is_search() || (defined('REST_REQUEST') && REST_REQUEST)) {
            return;
        }
        if (current_user_can('manage_woocommerce')) {
            return; // staff testing the search
        }
        $ua = (string) ($_SERVER['HTTP_USER_AGENT'] ?? '');
        if ($ua === '' || preg_match(self::BOTS, $ua)) {
            return;
        }
        $term = self::normalise((string) get_search_query(false));
        if ($term === '') {
            return;
        }
        // The same visitor repeating a search (reload, paging) counts once a minute.
        $key = 'omg_sq_' . md5(($_SERVER['REMOTE_ADDR'] ?? '') . '|' . $term);
        if (get_transient($key)) {
            return;
        }
        set_transient($key, 1, 60);
        global $wpdb, $wp_query;
        $found = (int) ($wp_query->found_posts ?? 0);
        $now = current_time('mysql', true);
        $t = self::table();
        $wpdb->query($wpdb->prepare(
            "INSERT INTO $t (term, hits, results, first_seen, last_seen) VALUES (%s, 1, %d, %s, %s)
             ON DUPLICATE KEY UPDATE hits = hits + 1, results = VALUES(results), last_seen = VALUES(last_seen)",
            $term,
            $found,
            $now,
            $now
        ));
        if (random_int(1, 200) === 1) {
            self::trim();
        }
    }

    private static function normalise(string $s): string
    {
        $s = trim((string) preg_replace('/\s+/u', ' ', wp_strip_all_tags($s)));
        $s = function_exists('mb_strtolower') ? mb_strtolower($s, 'UTF-8') : strtolower($s);
        $len = function_exists('mb_strlen') ? mb_strlen($s, 'UTF-8') : strlen($s);
        if ($len < 2 || $len > 100 || preg_match('#https?://|<|>#i', $s)) {
            return '';
        }
        return $s;
    }

    /** Keeps the table small: when it is over the limit the oldest, least searched terms go first. */
    private static function trim(): void
    {
        global $wpdb;
        $t = self::table();
        $n = (int) $wpdb->get_var("SELECT COUNT(*) FROM $t");
        if ($n > self::MAX_ROWS) {
            $wpdb->query('DELETE FROM ' . $t . ' ORDER BY hits ASC, last_seen ASC LIMIT ' . (int) ($n - self::MAX_ROWS + 1000));
        }
    }

    /* ---------------------------------------------------------------- signed routes */

    public static function routes(): void
    {
        $auth = [__CLASS__, 'authorised'];
        register_rest_route('omg/v1', '/ops/searches', ['methods' => 'GET', 'permission_callback' => $auth, 'callback' => [__CLASS__, 'searches']]);
        register_rest_route('omg/v1', '/ops/searches/delete', ['methods' => 'POST', 'permission_callback' => $auth, 'callback' => [__CLASS__, 'searches_delete']]);
        register_rest_route('omg/v1', '/ops/audit', ['methods' => 'GET', 'permission_callback' => $auth, 'callback' => [__CLASS__, 'audit']]);
        register_rest_route('omg/v1', '/ops/merchant', [
            ['methods' => 'GET', 'permission_callback' => $auth, 'callback' => [__CLASS__, 'merchant_get']],
            ['methods' => 'POST', 'permission_callback' => $auth, 'callback' => [__CLASS__, 'merchant_set']],
        ]);
    }

    /** @return true|WP_Error the Catalogue Connector's signature: HMAC-SHA256(secret, "<timestamp>.<body>"). */
    public static function authorised(WP_REST_Request $r)
    {
        $secret = (string) get_option('omg_connector_secret', '');
        $ts = (int) $r->get_header('x_omg_timestamp');
        $sig = (string) $r->get_header('x_omg_signature');
        if (strlen($secret) < 32 || $ts === 0 || $sig === '' || abs(time() - $ts) > 300) {
            return new WP_Error('omg_forbidden', 'Not signed.', ['status' => 403]);
        }
        $expected = hash_hmac('sha256', $ts . '.' . (string) $r->get_body(), $secret);
        return hash_equals($expected, $sig) ? true : new WP_Error('omg_forbidden', 'Bad signature.', ['status' => 403]);
    }

    public static function searches(WP_REST_Request $r)
    {
        global $wpdb;
        $t = self::table();
        $limit = max(1, min(5000, (int) ($r->get_param('limit') ?: 200)));
        $offset = max(0, (int) $r->get_param('offset'));
        $order = ['hits' => 'hits DESC', 'recent' => 'last_seen DESC', 'term' => 'term ASC', 'empty' => 'results ASC, hits DESC'][(string) $r->get_param('order')] ?? 'hits DESC';
        $where = '1=1';
        $args = [];
        $q = trim((string) $r->get_param('q'));
        if ($q !== '') {
            $where .= ' AND term LIKE %s';
            $args[] = '%' . $wpdb->esc_like(strtolower($q)) . '%';
        }
        if ($r->get_param('no_results')) {
            $where .= ' AND results = 0';
        }
        $total = (int) $wpdb->get_var($args ? $wpdb->prepare("SELECT COUNT(*) FROM $t WHERE $where", $args) : "SELECT COUNT(*) FROM $t WHERE $where");
        $sql = "SELECT term, hits, results, first_seen, last_seen FROM $t WHERE $where ORDER BY $order LIMIT %d OFFSET %d";
        $rows = $wpdb->get_results($wpdb->prepare($sql, array_merge($args, [$limit, $offset])), ARRAY_A) ?: [];
        $all = (int) $wpdb->get_var("SELECT COUNT(*) FROM $t");
        return ['total' => $total, 'all' => $all, 'items' => $rows];
    }

    /** {items:[{term, hits?}]} or {all:true}. With hits, only that many searches are taken off (new ones stay). */
    public static function searches_delete(WP_REST_Request $r)
    {
        global $wpdb;
        $t = self::table();
        $body = (array) $r->get_json_params();
        if (!empty($body['all'])) {
            $n = (int) $wpdb->query("DELETE FROM $t");
            return ['deleted' => $n];
        }
        $deleted = 0;
        foreach (array_slice((array) ($body['items'] ?? []), 0, 5000) as $it) {
            $term = self::normalise((string) ($it['term'] ?? ''));
            if ($term === '') {
                continue;
            }
            if (isset($it['hits'])) {
                $wpdb->query($wpdb->prepare("UPDATE $t SET hits = GREATEST(CAST(hits AS SIGNED) - %d, 0) WHERE term = %s", max(0, (int) $it['hits']), $term));
                $deleted += (int) $wpdb->query($wpdb->prepare("DELETE FROM $t WHERE term = %s AND hits = 0", $term));
            } else {
                $deleted += (int) $wpdb->query($wpdb->prepare("DELETE FROM $t WHERE term = %s", $term));
            }
        }
        return ['deleted' => $deleted];
    }

    /* ---------------------------------------------------------------- 2. listing audit facts */

    private const PHYSICAL = ['hardware', 'accessory'];

    public static function audit(WP_REST_Request $r)
    {
        if (!function_exists('wc_get_products')) {
            return new WP_Error('omg_no_woo', 'WooCommerce is not active.', ['status' => 503]);
        }
        $after = max(0, (int) $r->get_param('after'));
        $limit = max(1, min(100, (int) ($r->get_param('limit') ?: 50)));
        global $wpdb;
        $ids = array_map('intval', (array) $wpdb->get_col($wpdb->prepare(
            "SELECT ID FROM {$wpdb->posts} WHERE post_type = 'product' AND post_status = 'publish' AND ID > %d ORDER BY ID ASC LIMIT %d",
            $after,
            $limit
        )));
        $total = (int) $wpdb->get_var("SELECT COUNT(*) FROM {$wpdb->posts} WHERE post_type = 'product' AND post_status = 'publish'");
        $items = [];
        foreach ($ids as $id) {
            $p = wc_get_product($id);
            if ($p) {
                $items[] = self::facts($p);
            }
        }
        $last = $ids ? max($ids) : $after;
        return ['items' => $items, 'next' => count($ids) < $limit ? 0 : $last, 'total' => $total];
    }

    private static function terms(int $id, string $tax): int
    {
        if (!taxonomy_exists($tax)) {
            return -1; // this store has no such attribute
        }
        $t = wp_get_post_terms($id, $tax, ['fields' => 'ids']);
        return is_wp_error($t) ? 0 : count($t);
    }

    private static function facts(WC_Product $p): array
    {
        $id = $p->get_id();
        $type = (string) get_post_meta($id, '_omg_product_type', true);
        $cats = wp_get_post_terms($id, 'product_cat', ['fields' => 'slugs']);
        $price = (float) $p->get_price();
        if ($p->is_type('variable')) {
            $min = (float) $p->get_variation_price('min');
            $price = $min > 0 ? $min : $price;
        }
        $text = static fn (string $s): int => (int) (function_exists('mb_strlen') ? mb_strlen(trim(wp_strip_all_tags(strip_shortcodes($s))), 'UTF-8') : strlen(trim(wp_strip_all_tags($s))));
        return [
            'id' => $id,
            'external_id' => (string) get_post_meta($id, '_omg_external_id', true),
            'title' => html_entity_decode(wp_strip_all_tags($p->get_name()), ENT_QUOTES),
            'url' => get_permalink($id),
            'type' => $type,
            'physical' => in_array($type, self::PHYSICAL, true),
            'has_image' => (bool) $p->get_image_id(),
            'gallery' => count($p->get_gallery_image_ids()),
            'price' => $price,
            'in_stock' => $p->is_in_stock(),
            'description_len' => $text($p->get_description()),
            'short_len' => $text($p->get_short_description()),
            'categories' => is_wp_error($cats) ? [] : array_values($cats),
            'publishers' => self::terms($id, 'pa_publishers'),
            'developers' => self::terms($id, 'pa_developers'),
            'languages' => self::terms($id, 'pa_languages'),
            'genres' => self::terms($id, 'pa_genres'),
            'platforms' => self::terms($id, 'pa_platforms') >= 0 ? self::terms($id, 'pa_platforms') : self::terms($id, 'pa_platform'),
            'regions' => self::terms($id, 'pa_region'),
            'seo_title' => trim((string) get_post_meta($id, '_omg_seo_title', true)) !== '',
            'seo_description' => trim((string) get_post_meta($id, '_omg_seo_description', true)) !== '',
            'variations' => $p->is_type('variable') ? count($p->get_children()) : 0,
            'merchant' => self::merchant_of($id),
            'modified' => get_post_modified_time('c', true, $id),
        ];
    }

    /* ---------------------------------------------------------------- 3. merchant-only data */

    /** @return array<string,string> the Merchant Center values stored on a product (only the ones that are set). */
    public static function merchant_of(int $id): array
    {
        $out = [];
        foreach (self::MERCHANT_FIELDS as $f) {
            $v = (string) get_post_meta($id, '_omg_gmc_' . $f, true);
            if ($v !== '') {
                $out[$f] = $v;
            }
        }
        return $out;
    }

    private static function product_id(array $p): int
    {
        if (!empty($p['id'])) {
            return (int) $p['id'];
        }
        $ext = (string) ($p['external_id'] ?? '');
        if ($ext === '') {
            return 0;
        }
        global $wpdb;
        return (int) $wpdb->get_var($wpdb->prepare("SELECT post_id FROM {$wpdb->postmeta} WHERE meta_key = '_omg_external_id' AND meta_value = %s LIMIT 1", $ext));
    }

    public static function merchant_get(WP_REST_Request $r)
    {
        $id = self::product_id(['id' => $r->get_param('id'), 'external_id' => $r->get_param('external_id')]);
        return $id ? ['id' => $id, 'merchant' => self::merchant_of($id)] : new WP_Error('omg_not_found', 'No such product.', ['status' => 404]);
    }

    /** {items:[{id|external_id, merchant:{title, description, brand, product_type, gpc, exclude}}]}; "" clears a field. */
    public static function merchant_set(WP_REST_Request $r)
    {
        $done = 0;
        $missing = [];
        foreach (array_slice((array) ($r->get_json_params()['items'] ?? []), 0, 200) as $it) {
            $id = self::product_id((array) $it);
            if (!$id || get_post_type($id) !== 'product') {
                $missing[] = $it['id'] ?? $it['external_id'] ?? '?';
                continue;
            }
            foreach ((array) ($it['merchant'] ?? []) as $f => $v) {
                if (!in_array($f, self::MERCHANT_FIELDS, true)) {
                    continue;
                }
                $v = $f === 'description' ? trim(wp_strip_all_tags((string) $v)) : trim(sanitize_text_field((string) $v));
                $v === '' ? delete_post_meta($id, '_omg_gmc_' . $f) : update_post_meta($id, '_omg_gmc_' . $f, $f === 'description' ? mb_substr($v, 0, 5000) : mb_substr($v, 0, 150));
            }
            $done++;
        }
        if ($done) {
            if (class_exists('OMG_Markets_Feed')) {
                OMG_Markets_Feed::flush(); // the stored Merchant feeds are out of date
            }
        }
        return ['updated' => $done, 'missing' => $missing];
    }
}

OMG_Ops::init();
