<?php
/**
 * Live products keep their store title when OMGGamer OS republishes them. After games were repaired in the OS
 * (they had been marked as game currency), this sets each listing's title from the listing data the OS sends.
 * wp eval-file retitle-games.php          dry run
 * wp eval-file retitle-games.php apply    change the titles (web addresses stay)
 */
$games = [
    '46566a3e-873e-42de-8bbb-79bafdc9b6ca' => 'Red Dead Redemption 2',
    '91e3df1d-faae-44ca-b4b2-ae46a9ee12eb' => 'Grand Theft Auto V',
    'aa80b98d-594c-4d82-94bf-50efbbfcab98' => 'Fallout 76',
    'f7e70a5f-753f-49df-92fd-0a4f43099823' => 'Grand Theft Auto V Enhanced & Great White Shark Card',
];
$apply = in_array('apply', $args ?? [], true);
$total = $changed = 0;
foreach ($games as $group => $name) {
    $ids = get_posts(['post_type' => 'product', 'post_status' => 'publish', 'numberposts' => -1, 'fields' => 'ids',
        'meta_key' => '_omg_listing_group', 'meta_value' => $group]);
    echo "== $name: " . count($ids) . " published\n";
    foreach ($ids as $id) {
        $total++;
        $platform = (string) get_post_meta($id, '_omg_listing_platform', true);
        $region = (string) get_post_meta($id, '_omg_listing_region', true);
        $edition = (string) get_post_meta($id, '_omg_listing_edition', true);
        $delivery = (string) get_post_meta($id, '_omg_listing_type', true);
        $type = ['Gift' => 'gift_link', 'Account' => 'game_account'][$delivery] ?? 'game';
        if ($region === '' || (string) get_post_meta($id, '_omg_product_type', true) === 'game_currency') {
            echo "SKIP $id: " . get_the_title($id) . "\n";
            continue;
        }
        $new = omg_listing_title($name, in_array(strtolower($platform), ['', 'other', 'any'], true) ? [] : [$platform],
            [$region], $type, $edition === 'Standard' ? '' : $edition, false);
        $old = html_entity_decode(get_the_title($id), ENT_QUOTES);
        $plain = static fn ($s) => str_replace(["\u{2013}", "\u{2014}"], '-', $s);
        if ($plain($old) === $new) {
            continue;
        }
        $changed++;
        echo "$id: $old => $new\n";
        if ($apply) {
            $p = wc_get_product($id);
            $p->set_name($new);
            $p->save();
        }
    }
}
echo ($apply ? 'Changed ' : 'Would change ') . "$changed of $total\n";
