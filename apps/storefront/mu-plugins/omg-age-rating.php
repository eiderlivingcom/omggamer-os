<?php
/**
 * Plugin Name: OMGGamer age rating
 * Description: PEGI age badge with its content descriptors on game product pages. A rating typed on the product
 *              (custom fields omg_age_rating, e.g. "PEGI 18", and omg_age_descriptors) wins; otherwise it is read from
 *              the Steam store entry with exactly the same game name. No rating found = no badge, never a guess.
 *              Official artwork in uploads/omg-pegi/{3,7,12,16,18}.png replaces the drawn badge.
 * Version: 1.0.0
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

    public static function init(): void
    {
        add_action('wp_footer', [__CLASS__, 'footer'], 20);
        add_filter('cron_schedules', static function (array $s): array {
            $s['omg_ten_minutes'] = ['interval' => 600, 'display' => 'Every 10 minutes'];
            return $s;
        });
        add_action(self::HOOK, [__CLASS__, 'batch']);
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

    /* ------------------------------------------------------------ the badge */

    /** @return array{rating: int, descriptors: string}|null */
    private static function of(int $id): ?array
    {
        $typed = self::number(get_post_meta($id, 'omg_age_rating', true));
        if ($typed) {
            return ['rating' => $typed, 'descriptors' => self::descriptors((string) get_post_meta($id, 'omg_age_descriptors', true))];
        }
        $c = get_post_meta($id, self::CACHE, true);
        return is_array($c) && !empty($c['rating']) && isset(self::RATINGS[(int) $c['rating']]) ? ['rating' => (int) $c['rating'], 'descriptors' => (string) $c['descriptors']] : null;
    }

    public static function card(int $rating, string $descriptors): string
    {
        $file = "omg-pegi/$rating.png";
        $upload = wp_upload_dir(null, false);
        if (file_exists($upload['basedir'] . '/' . $file)) {
            $badge = '<img class="omg-age-art" src="' . esc_url($upload['baseurl'] . '/' . $file) . '" alt="" width="56" height="68">';
        } else {
            $badge = '<span class="omg-age-badge" aria-hidden="true"><span class="omg-age-num" style="background:' . self::RATINGS[$rating] . '">' . $rating . '</span><span class="omg-age-site">www.pegi.info</span></span>';
        }
        return '<div id="omg-age" class="omg-age">' . $badge . '<div class="omg-age-text"><strong>PEGI ' . $rating . '</strong>'
            . ($descriptors !== '' ? '<span>' . esc_html($descriptors) . '</span>' : '') . '</div></div>';
    }

    public static function css(): string
    {
        return '<style id="omg-age-rating">'
            . '.omg-age{display:flex;align-items:center;gap:18px;padding:14px 18px;margin:14px 0 0;border:1px solid #2e2548;border-radius:12px;background:#18181d;width:100%;box-sizing:border-box}'
            . '.omg-age-badge{flex:0 0 56px;display:flex;flex-direction:column;background:#0b0b0b;border:2px solid #0b0b0b;outline:1px solid #3a3a40}'
            . '.omg-age-num{display:flex;align-items:center;justify-content:center;height:54px;color:#fff;font:800 36px/1 "Arial Narrow",Arial,Helvetica,sans-serif;letter-spacing:-2px;padding-right:2px}'
            . '.omg-age-site{display:block;text-align:center;color:#fff;font:700 7px/13px Arial,Helvetica,sans-serif}'
            . '.omg-age-art{flex:0 0 56px;width:56px;height:auto}'
            . '.omg-age-text{display:flex;flex-direction:column;gap:3px;min-width:0}'
            . '.omg-age-text strong{color:#fff;font:600 18px/1.3 Poppins,sans-serif}'
            . '.omg-age-text span{color:#a9a7b3;font:400 15px/1.45 Poppins,sans-serif}'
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
  var after = document.getElementById('omg-dg-specs');
  if (!after || document.getElementById('omg-age')) return;
  after.insertAdjacentHTML('afterend', <?php echo wp_json_encode(self::card($r['rating'], $r['descriptors'])); ?>);
})();
</script>
        <?php
    }
}

OMG_Age_Rating::init();
