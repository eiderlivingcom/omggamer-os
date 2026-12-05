<?php
/**
 * One-off (wp eval-file): the Red Dead Redemption 2 listings were all named from one AI title (Ultimate, Global,
 * PC). Rename each from its own options, give it a matching permalink (the old one redirects) and its own search
 * texts. Everything changed is backed up first. Pass "apply" to write; without it this is a dry run.
 */

$apply = in_array('apply', $args ?? [], true);
$game = 'Red Dead Redemption 2';
global $wpdb;
$ids = $wpdb->get_col($wpdb->prepare(
    "SELECT ID FROM {$wpdb->posts} WHERE post_type = 'product' AND post_status = 'publish' AND post_title LIKE %s ORDER BY ID",
    $wpdb->esc_like($game . ' Ultimate Edition (Global) (PC)') . '%'
));
$backup = [];
$seen = [];
$types = ['key' => 'game', '' => 'game', 'gift' => 'gift_link', 'account' => 'game_account', 'gift card' => 'gift_card'];
foreach ($ids as $id) {
    $id = (int) $id;
    $m = static fn (string $k): string => trim((string) get_post_meta($id, $k, true));
    $edition = $m('_omg_listing_edition');
    $edition = strcasecmp($edition, 'Standard') === 0 ? '' : $edition;
    $region = $m('_omg_listing_region');
    $platform = $m('_omg_listing_platform');
    $delivery = strtolower($m('_omg_listing_type'));
    if ($region === '' || $platform === '') {
        echo "SKIP $id: no listing region/platform\n";
        continue;
    }
    $other = in_array(strtolower($platform), ['other', 'any'], true);
    $name = $game . ($edition !== '' && stripos($edition, 'edition') === false ? '' : '');
    $title = omg_listing_title($game, $other ? [] : [$platform], [$region], $types[$delivery] ?? 'game', $edition, false);
    $device = $other ? '' : explode(' / ', omg_title_devices($platform))[0];
    if (strcasecmp($platform, 'Rockstar Games') === 0) {
        $device = 'PC';
    }
    $main = strpos($m('_omg_external_id'), '~') === false;
    $keyword = strtolower(trim($game . ' ' . $device));
    $slug = $main ? sanitize_title($keyword) : sanitize_title(trim($game . ' ' . $edition . ' ' . $region . ' ' . ($other ? '' : $platform) . ' ' . (in_array($delivery, ['', 'key'], true) ? '' : $delivery)));
    $slug = str_replace('xbox-series-xs', 'xbox-series-x-s', $slug);
    $n = 1;
    $base = $slug;
    while (isset($seen[$slug])) {
        $slug = $base . '-' . (++$n);
    }
    $seen[$slug] = true;
    $post = get_post($id);
    $desc = "Buy $title. Check the platform and region before you buy. Delivered digitally.";
    echo "$id | $title | /$slug/\n";
    if (!$apply) {
        continue;
    }
    $keys = ['rank_math_title', 'rank_math_description', 'rank_math_focus_keyword', '_omg_seo_title', '_omg_seo_description', '_omg_seo_focus_keyword', '_omg_product_type'];
    $backup[$id] = ['title' => $post->post_title, 'slug' => $post->post_name, 'excerpt' => $post->post_excerpt, 'meta' => array_combine($keys, array_map($m, $keys))];
    wp_update_post(wp_slash(['ID' => $id, 'post_title' => $title, 'post_name' => $slug, 'post_excerpt' => "<p>$title. Delivered digitally to your email and account dashboard.</p>"]));
    foreach (['rank_math_title' => $title, '_omg_seo_title' => $title, 'rank_math_description' => $desc, '_omg_seo_description' => $desc, 'rank_math_focus_keyword' => $keyword, '_omg_seo_focus_keyword' => $keyword, '_omg_product_type' => 'game'] as $k => $v) {
        update_post_meta($id, $k, wp_slash($v));
    }
    if (taxonomy_exists('pa_languages') && !wp_get_object_terms($id, 'pa_languages', ['fields' => 'ids'])) {
        wp_set_object_terms($id, 'English', 'pa_languages', true);
        $attrs = (array) get_post_meta($id, '_product_attributes', true);
        $attrs['pa_languages'] = ['name' => 'pa_languages', 'value' => '', 'position' => count($attrs), 'is_visible' => 1, 'is_variation' => 0, 'is_taxonomy' => 1];
        update_post_meta($id, '_product_attributes', $attrs);
        $backup[$id]['added_language'] = true;
    }
    wc_delete_product_transients($id);
}
if ($apply) {
    $file = getenv('HOME') . '/omg-rdr2-backup-' . gmdate('YmdHis') . '.json';
    file_put_contents($file, wp_json_encode($backup));
    chmod($file, 0600);
    do_action('omg_markets_rates_updated'); // feeds rebuild on the next fetch
    echo "APPLIED " . count($backup) . " (backup $file)\n";
} else {
    echo "DRY RUN " . count($ids) . " listings\n";
}
