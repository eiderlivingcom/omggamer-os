<?php
/**
 * Plugin Name: OMGGamer age rating
 * Description: PEGI age badge with its content descriptors on game product pages, under the Genre chips. Where the rating comes
 *              from, first match wins: 1. a rating typed on the product (custom fields omg_age_rating, e.g. "PEGI 18",
 *              and omg_age_descriptors); 2. a game rule (WooCommerce > Age ratings: this game has this rating, for
 *              every listing of the game, now and later); 3. the Steam store entry with exactly the same game name.
 *              No rating found = no badge, never a guess.
 *              Official artwork in uploads/omg-pegi/{3,7,12,16,18}.png replaces the drawn badge.
 * Version: 1.1.0
 */

if (!defined('ABSPATH')) {
    exit;
}

final class OMG_Age_Rating
{
    private const RATINGS = [3 => '#7ba30a', 7 => '#7ba30a', 12 => '#e38a00', 16 => '#e38a00', 18 => '#d5232b'];
    private const TYPES = ['game', 'dlc', 'game_account'];
    private const CACHE = '_omg_pegi';
    private const HOOK = 'omg_age_rating_batch';
    private const BATCH = 25;
    private const RULES = 'omg_age_rules';
    private const PRESETS = 'omg_age_presets';
    /** PEGI's own content descriptors; "Strong Language" is how Steam words PEGI's "Bad Language". */
    public const DESCRIPTORS = ['Violence', 'Strong Language', 'Fear', 'Gambling', 'Sex', 'Drugs', 'Discrimination', 'In-Game Purchases'];
    /** Descriptors a rating starts with in the form; staff change them under WooCommerce > Age ratings. */
    private const DEFAULT_PRESETS = [3 => [], 7 => ['Fear'], 12 => ['Violence'], 16 => ['Violence', 'Strong Language'], 18 => ['Violence', 'Strong Language']];

    public static function init(): void
    {
        add_action('wp_footer', [__CLASS__, 'footer'], 20);
        add_filter('cron_schedules', static function (array $s): array {
            $s['omg_ten_minutes'] = ['interval' => 600, 'display' => 'Every 10 minutes'];
            return $s;
        });
        add_action(self::HOOK, [__CLASS__, 'batch']);
        add_action('admin_menu', [__CLASS__, 'menu']);
        add_action('admin_post_omg_age_save', [__CLASS__, 'save']);
        add_action('init', static function (): void {
            if (!wp_next_scheduled(self::HOOK)) {
                wp_schedule_event(time() + 60, 'omg_ten_minutes', self::HOOK);
            }
        });
    }

    /* ------------------------------------------------------------ names and values */

    public static function normalise(string $name): string
    {
        $name = html_entity_decode($name, ENT_QUOTES | ENT_HTML5, 'UTF-8');
        $name = str_replace(['™', '®', '©'], '', $name);
        $name = str_replace('&', ' and ', $name);
        return trim(preg_replace('/[^\p{L}\p{N}]+/u', ' ', function_exists('mb_strtolower') ? mb_strtolower($name, 'UTF-8') : strtolower($name)));
    }

    /** The name before "(Region) (Device) - Store - Type": what the game is sold as, edition included. */
    private static function sold_as(string $title): string
    {
        $title = html_entity_decode($title, ENT_QUOTES | ENT_HTML5, 'UTF-8');
        return trim(preg_split('/\s*\(|\s+[–—-]\s+(?=(?:Steam|Xbox|PlayStation|PSN|Nintendo|Epic|EA|Ubisoft|GOG|Rockstar|Battle\.net|Microsoft|Digital|PC)\b)/u', $title)[0]);
    }

    /** "Red Dead Redemption 2 Ultimate Edition (Asia) ..." with edition "Ultimate Edition" -> "Red Dead Redemption 2". */
    public static function game_name(string $title, string $edition = ''): string
    {
        $name = self::sold_as($title);
        if ($edition !== '' && strcasecmp($edition, 'Standard') !== 0) {
            $name = trim(preg_replace('/[\s:–—-]*' . preg_quote($edition, '/') . '\s*$/iu', '', $name)) ?: $name;
        }
        return trim(preg_replace('/[\s:–—-]*\b(?:Standard|Deluxe|Ultimate|Gold|Special|Premium|Complete|Definitive|Digital Deluxe|Game of the Year|GOTY)(?:\s+Edition)?\s*$/iu', '', $name)) ?: $name;
    }

    private static function number($value): int
    {
        return preg_match('/\b(18|16|12|7|3)\b/', (string) $value, $m) ? (int) $m[1] : 0;
    }

    private static function descriptors(string $text): string
    {
        $parts = array_filter(array_map('trim', preg_split('/[\r\n,;]+/', wp_strip_all_tags($text))));
        return implode(', ', array_unique($parts));
    }

    /* ------------------------------------------------------------ Steam lookup */

    /** @return array|null decoded JSON, null when Steam could not be asked (try again later). */
    private static function get(string $url): ?array
    {
        $r = wp_remote_get($url, ['timeout' => 12, 'user-agent' => 'store-age-rating']);
        if (is_wp_error($r) || (int) wp_remote_retrieve_response_code($r) !== 200) {
            return null;
        }
        $data = json_decode((string) wp_remote_retrieve_body($r), true);
        return is_array($data) ? $data : null;
    }

    /** @return array{rating: int, descriptors: string, appid: int}|null  rating 0 = Steam has none; null = retry later. */
    public static function lookup(string $game, int $appid = 0, string $title = ''): ?array
    {
        $none = ['rating' => 0, 'descriptors' => '', 'appid' => 0];
        if (!$appid) {
            $want = self::normalise($game);
            if ($want === '') {
                return $none;
            }
            $found = self::get('https://store.steampowered.com/api/storesearch/?cc=de&l=english&term=' . rawurlencode($game));
            if ($found === null) {
                return null;
            }
            // The name as sold first ("Age of Empires II: Definitive Edition"), then the game without its edition.
            foreach (array_filter([self::normalise(self::sold_as($title)), $want]) as $name) {
                foreach ((array) ($found['items'] ?? []) as $item) {
                    if (self::normalise((string) ($item['name'] ?? '')) === $name) {
                        $appid = (int) $item['id'];
                        break 2;
                    }
                }
            }
            if (!$appid) {
                return $none;
            }
        }
        $data = self::get('https://store.steampowered.com/api/appdetails?cc=de&l=english&appids=' . $appid);
        if ($data === null) {
            return null;
        }
        $pegi = $data[$appid]['data']['ratings']['pegi'] ?? null;
        $rating = self::number($pegi['rating'] ?? '');
        return $rating ? ['rating' => $rating, 'descriptors' => self::descriptors((string) ($pegi['descriptors'] ?? '')), 'appid' => $appid] : $none;
    }

    /** Fill in products that have not been looked up yet (also: wp eval 'OMG_Age_Rating::batch(500);'). */
    public static function batch($limit = 0): array
    {
        $done = ['looked_up' => 0, 'rated' => 0, 'stopped' => false];
        $ids = get_posts([
            'post_type' => 'product', 'post_status' => 'publish', 'fields' => 'ids', 'numberposts' => (int) $limit ?: self::BATCH,
            'meta_query' => [
                ['key' => self::CACHE, 'compare' => 'NOT EXISTS'],
                ['key' => '_omg_product_type', 'value' => self::TYPES, 'compare' => 'IN'],
            ],
        ]);
        $seen = [];
        foreach ($ids as $id) {
            $title = (string) get_post_field('post_title', $id);
            $game = self::game_name($title, (string) get_post_meta($id, '_omg_listing_edition', true));
            $appid = (int) get_post_meta($id, '_omg_steam_app_id', true);
            $key = 'omg_pegi_' . md5($appid ?: self::normalise(self::sold_as($title)) . '|' . self::normalise($game));
            $result = $seen[$key] ?? (get_transient($key) ?: null);
            if (!$result) {
                $result = self::lookup($game, $appid, $title);
                if ($result === null) {
                    $done['stopped'] = true; // Steam is busy or unreachable: the next run continues
                    break;
                }
                set_transient($key, $result, WEEK_IN_SECONDS);
                usleep(400000);
            }
            $seen[$key] = $result;
            update_post_meta($id, self::CACHE, $result);
            $done['looked_up']++;
            $done['rated'] += $result['rating'] ? 1 : 0;
        }
        return $done;
    }


    /* ------------------------------------------------------------ game rules and presets (WooCommerce > Age ratings) */

    /** @return array<string,array{name:string,rating:int,descriptors:string}> keyed by the normalised game name. */
    public static function rules(): array
    {
        $r = get_option(self::RULES, []);
        return is_array($r) ? $r : [];
    }

    /** @return array<int,string[]> the descriptors a rating starts with. */
    public static function presets(): array
    {
        $p = get_option(self::PRESETS, null);
        return is_array($p) ? $p + self::DEFAULT_PRESETS : self::DEFAULT_PRESETS;
    }

    /** The rule of a product's game: the same game, whatever the platform, edition or region. */
    private static function rule_for(int $id): ?array
    {
        $rules = self::rules();
        if (!$rules) {
            return null;
        }
        $title = (string) get_post_field('post_title', $id);
        foreach ([self::game_name($title, (string) get_post_meta($id, '_omg_listing_edition', true)), self::sold_as($title)] as $name) {
            $r = $rules[self::normalise($name)] ?? null;
            if ($r && isset(self::RATINGS[(int) $r['rating']])) {
                return ['rating' => (int) $r['rating'], 'descriptors' => (string) $r['descriptors']];
            }
        }
        return null;
    }

    public static function menu(): void
    {
        add_submenu_page('woocommerce', 'Age ratings', 'Age ratings', 'manage_woocommerce', 'omg-age-ratings', [__CLASS__, 'page']);
    }

    private static function descriptor_boxes(string $name, array $checked): string
    {
        $out = '';
        foreach (self::DESCRIPTORS as $d) {
            $out .= '<label style="display:inline-block;margin:0 10px 4px 0"><input type="checkbox" name="' . esc_attr($name) . '[]" value="' . esc_attr($d) . '"' . (in_array($d, $checked, true) ? ' checked' : '') . '> ' . esc_html($d) . '</label>';
        }
        return $out;
    }

    private static function rating_select(string $name, int $current): string
    {
        $out = '<select name="' . esc_attr($name) . '" class="omg-age-rating-select">';
        foreach (array_keys(self::RATINGS) as $n) {
            $out .= '<option value="' . $n . '"' . selected($current, $n, false) . '>PEGI ' . $n . '</option>';
        }
        return $out . '</select>';
    }

    public static function page(): void
    {
        if (!current_user_can('manage_woocommerce')) {
            return;
        }
        $presets = self::presets();
        $rules = self::rules();
        uasort($rules, static fn ($a, $b) => strcasecmp($a['name'], $b['name']));
        echo '<div class="wrap"><h1>Age ratings</h1>';
        if (isset($_GET['saved'])) {
            echo '<div class="notice notice-success is-dismissible"><p>Saved.</p></div>';
        }
        echo '<p>The PEGI badge shows under the Genre chips on a product page. A rating typed on a product wins; then the game rules below; then the rating Steam lists for the same game name. Games with no rating show no badge.</p>';
        echo '<form method="post" action="' . esc_url(admin_url('admin-post.php')) . '">';
        wp_nonce_field('omg_age_save');
        echo '<input type="hidden" name="action" value="omg_age_save">';

        echo '<h2>Rating presets</h2><p>The descriptors a rating starts with when you pick it for a game. You can still change them per game.</p><table class="widefat striped" style="max-width:980px"><tbody>';
        foreach (array_keys(self::RATINGS) as $n) {
            echo '<tr><th style="width:90px">PEGI ' . $n . '</th><td>' . self::descriptor_boxes('preset[' . $n . ']', $presets[$n] ?? []) . '</td></tr>';
        }
        echo '</tbody></table>';

        echo '<h2>Games</h2><p>Every listing of the game (any platform, edition or region) gets this rating, now and for new listings later. Type the game name as it is sold, without the platform.</p>';
        echo '<table class="widefat striped" style="max-width:980px"><thead><tr><th>Game</th><th style="width:110px">Rating</th><th>Descriptors</th><th style="width:70px">Remove</th></tr></thead><tbody>';
        $i = 0;
        foreach ($rules as $key => $r) {
            $i++;
            echo '<tr><td><input type="hidden" name="rule[' . $i . '][key]" value="' . esc_attr($key) . '"><input type="text" name="rule[' . $i . '][name]" value="' . esc_attr($r['name']) . '" class="regular-text"></td>'
                . '<td>' . self::rating_select('rule[' . $i . '][rating]', (int) $r['rating']) . '</td>'
                . '<td>' . self::descriptor_boxes('rule[' . $i . '][descriptors]', array_map('trim', explode(',', (string) $r['descriptors']))) . '</td>'
                . '<td><input type="checkbox" name="rule[' . $i . '][remove]" value="1"></td></tr>';
        }
        $n = $i + 1;
        echo '<tr><td><input type="text" name="rule[' . $n . '][name]" class="regular-text" placeholder="Add a game, e.g. Red Dead Redemption 2" list="omg-age-games"></td>'
            . '<td>' . self::rating_select('rule[' . $n . '][rating]', 18) . '</td>'
            . '<td>' . self::descriptor_boxes('rule[' . $n . '][descriptors]', $presets[18] ?? []) . '</td><td></td></tr>';
        echo '</tbody></table>';
        echo '<datalist id="omg-age-games">';
        foreach (get_posts(['post_type' => 'product', 'post_status' => 'publish', 'numberposts' => 400, 'fields' => 'ids', 'orderby' => 'title', 'order' => 'ASC', 'meta_query' => [['key' => '_omg_product_type', 'value' => self::TYPES, 'compare' => 'IN']]]) as $pid) {
            echo '<option value="' . esc_attr(self::game_name((string) get_post_field('post_title', $pid), (string) get_post_meta($pid, '_omg_listing_edition', true))) . '">';
        }
        echo '</datalist>';
        $js = wp_json_encode(array_map(static fn ($v) => array_values($v), $presets));
        echo '<script>(function(){var presets=' . $js . ';document.querySelectorAll(".omg-age-rating-select").forEach(function(s){s.addEventListener("change",function(){var row=s.closest("tr"),want=presets[s.value]||[];row.querySelectorAll("input[type=checkbox][value]:not([name$=\"[remove]\"])").forEach(function(c){c.checked=want.indexOf(c.value)>-1;});});});})();</script>';
        submit_button('Save age ratings');
        echo '</form></div>';
    }

    public static function save(): void
    {
        if (!current_user_can('manage_woocommerce')) {
            wp_die('Not allowed.', 403);
        }
        check_admin_referer('omg_age_save');
        $clean = static fn ($list) => array_values(array_intersect(self::DESCRIPTORS, array_map('sanitize_text_field', (array) $list)));
        $presets = [];
        foreach (array_keys(self::RATINGS) as $n) {
            $presets[$n] = $clean($_POST['preset'][$n] ?? []);
        }
        update_option(self::PRESETS, $presets, false);
        $rules = [];
        foreach ((array) ($_POST['rule'] ?? []) as $r) {
            $name = trim(sanitize_text_field(wp_unslash((string) ($r['name'] ?? ''))));
            $rating = (int) ($r['rating'] ?? 0);
            if ($name === '' || !empty($r['remove']) || !isset(self::RATINGS[$rating])) {
                continue;
            }
            $key = self::normalise($name);
            if ($key !== '') {
                $rules[$key] = ['name' => $name, 'rating' => $rating, 'descriptors' => implode(', ', $clean(wp_unslash($r['descriptors'] ?? [])))];
            }
        }
        update_option(self::RULES, $rules, false);
        wp_safe_redirect(admin_url('admin.php?page=omg-age-ratings&saved=1'));
        exit;
    }

    /* ------------------------------------------------------------ the badge */

    /** @return array{rating: int, descriptors: string}|null */
    private static function of(int $id): ?array
    {
        $typed = self::number(get_post_meta($id, 'omg_age_rating', true));
        if ($typed) {
            return ['rating' => $typed, 'descriptors' => self::descriptors((string) get_post_meta($id, 'omg_age_descriptors', true))];
        }
        $rule = self::rule_for($id);
        if ($rule) {
            return $rule;
        }
        $c = get_post_meta($id, self::CACHE, true);
        return is_array($c) && !empty($c['rating']) && isset(self::RATINGS[(int) $c['rating']]) ? ['rating' => (int) $c['rating'], 'descriptors' => (string) $c['descriptors']] : null;
    }

    public static function card(int $rating, string $descriptors): string
    {
        $file = "omg-pegi/$rating.png";
        $upload = wp_upload_dir(null, false);
        if (file_exists($upload['basedir'] . '/' . $file)) {
            $badge = '<img class="omg-age-art" src="' . esc_url($upload['baseurl'] . '/' . $file) . '" alt="" width="38" height="46">';
        } else {
            $badge = '<span class="omg-age-badge" aria-hidden="true"><span class="omg-age-num" style="background:' . self::RATINGS[$rating] . '">' . $rating . '</span><span class="omg-age-site">www.pegi.info</span></span>';
        }
        return '<div id="omg-age" class="omg-age">' . $badge . '<div class="omg-age-text"><strong>PEGI ' . $rating . '</strong>'
            . ($descriptors !== '' ? '<span>' . esc_html($descriptors) . '</span>' : '') . '</div></div>';
    }

    public static function css(): string
    {
        return '<style id="omg-age-rating">'
            . '.omg-age{display:flex;align-items:center;gap:12px;padding:10px 14px;margin:24px 0 0;border:1px solid #2e2548;border-radius:12px;background:#18181d;width:100%;box-sizing:border-box}'
            . '.omg-age-badge{flex:0 0 38px;display:flex;flex-direction:column;background:#0b0b0b;border:2px solid #0b0b0b;outline:1px solid #3a3a40}'
            . '.omg-age-num{display:flex;align-items:center;justify-content:center;height:36px;color:#fff;font:800 24px/1 "Arial Narrow",Arial,Helvetica,sans-serif;letter-spacing:-2px;padding-right:2px}'
            . '.omg-age-site{display:block;text-align:center;color:#fff;font:700 5px/9px Arial,Helvetica,sans-serif}'
            . '.omg-age-art{flex:0 0 38px;width:38px;height:auto}'
            . '.omg-age-text{display:flex;flex-direction:column;gap:1px;min-width:0}'
            . '.omg-age-text strong{color:#fff;font:600 14px/1.3 Poppins,sans-serif}'
            . '.omg-age-text span{color:#a9a7b3;font:400 12.5px/1.4 Poppins,sans-serif}'
            . '</style>';
    }

    public static function footer(): void
    {
        $id = (function_exists('is_product') && is_product()) ? (int) get_queried_object_id() : 0;
        $r = $id ? self::of($id) : null;
        if (!$r) {
            return;
        }
        echo self::css();
        ?>
<script id="omg-age-rating-js">
(function(){
  if (document.getElementById('omg-age')) return;
  var html = <?php echo wp_json_encode(self::card($r['rating'], $r['descriptors'])); ?>;
  // Under the Genre chips (the Languages and Genre column); without that column, after the Specifications.
  var col = document.getElementById('omg-dg-meta-col'), genre = document.getElementById('omg-dg-genre'), specs = document.getElementById('omg-dg-specs');
  if (col) col.insertAdjacentHTML('beforeend', html);
  else if (genre) genre.insertAdjacentHTML('afterend', html);
  else if (specs) specs.insertAdjacentHTML('afterend', html);
})();
</script>
        <?php
    }
}

OMG_Age_Rating::init();
