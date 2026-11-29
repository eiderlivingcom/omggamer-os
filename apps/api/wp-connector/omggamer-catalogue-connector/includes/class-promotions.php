<?php
/**
 * Promotions from OMGGamer OS (connector 1.11): the cart's daily deal and product-page bundles.
 *
 * OMGGamer OS sends live/scheduled deals and active bundles to POST /promotions; they are kept in one option.
 * Prices from OS are in the store's base currency and are converted for the shopper's market like every
 * other price. Discounts are cart fee lines ("Deal of the day", "Bundle: …"), never below an item's floor
 * price (supplier cost + minimum profit). The deal is limited to one unit per order and to the deal's
 * quantity; bundles give the full discount when every item is in the cart and the partial one for 2+.
 */

if (!defined('ABSPATH')) {
    exit;
}

class OMG_Connector_Promotions
{
    const OPTION = 'omg_connector_promotions';
    const SOLD = 'omg_connector_deal_sold';

    /** @var float promotion discounts in the current cart (shopper currency), for the service fee */
    private static $discount = 0.0;

    public static function init()
    {
        add_action('wp_ajax_omg_deal_add', [__CLASS__, 'ajax_deal']);
        add_action('wp_ajax_nopriv_omg_deal_add', [__CLASS__, 'ajax_deal']);
        add_action('wp_ajax_omg_bundle_add', [__CLASS__, 'ajax_bundle']);
        add_action('wp_ajax_nopriv_omg_bundle_add', [__CLASS__, 'ajax_bundle']);
        add_action('woocommerce_cart_calculate_fees', [__CLASS__, 'fees'], 20);
        add_action('woocommerce_checkout_create_order_line_item', [__CLASS__, 'line_meta'], 20, 4);
        add_filter('woocommerce_hidden_order_itemmeta', [__CLASS__, 'hidden_meta']);
        add_action('woocommerce_order_status_processing', [__CLASS__, 'count_sold'], 30);
        add_action('woocommerce_payment_complete', [__CLASS__, 'count_sold'], 30);
        add_action('wp_footer', [__CLASS__, 'cart_box'], 86);
        add_action('wp_footer', [__CLASS__, 'bundle_box'], 86);
    }

    // ------------------------------------------------------------------ data

    /** POST /promotions {deals:[...], bundles:[...]} from OMGGamer OS. */
    public static function save(array $data)
    {
        $clean = static function ($v) {
            return is_scalar($v) || $v === null ? $v : null;
        };
        $deals = [];
        foreach ((array) ($data['deals'] ?? []) as $d) {
            if (!is_array($d) || empty($d['id']) || empty($d['wc_id'])) {
                continue;
            }
            $deals[] = array_map($clean, array_intersect_key($d, array_flip(['id', 'variant_id', 'wc_id', 'price', 'compare', 'floor', 'quantity', 'sold', 'starts_at', 'ends_at', 'show_counts'])));
        }
        $bundles = [];
        foreach ((array) ($data['bundles'] ?? []) as $b) {
            if (!is_array($b) || empty($b['id']) || empty($b['items']) || !is_array($b['items'])) {
                continue;
            }
            $items = [];
            foreach (array_slice($b['items'], 0, 4) as $i) {
                if (!empty($i['wc_id'])) {
                    $items[] = ['variant_id' => (string) ($i['variant_id'] ?? ''), 'wc_id' => (int) $i['wc_id']];
                }
            }
            if (count($items) >= 2) {
                $cats = [];
                foreach (array_slice((array) ($b['categories'] ?? []), 0, 30) as $c) {
                    if (is_array($c) && (!empty($c['slug']) || !empty($c['name']))) {
                        $cats[] = ['slug' => sanitize_title((string) ($c['slug'] ?? '')), 'name' => sanitize_text_field((string) ($c['name'] ?? ''))];
                    }
                }
                $bundles[] = [
                    'id' => (string) $b['id'],
                    'name' => sanitize_text_field((string) ($b['name'] ?? '')),
                    'discount_pct' => (float) ($b['discount_pct'] ?? 0),
                    'partial_pct' => (float) ($b['partial_pct'] ?? 0),
                    'items' => $items,
                    'categories' => $cats,
                ];
            }
        }
        // The store's own sale count wins when it is higher (orders reach OS a moment later).
        $sold = (array) get_option(self::SOLD, []);
        foreach ($deals as &$d) {
            $d['sold'] = max((int) ($d['sold'] ?? 0), (int) ($sold[$d['id']] ?? 0));
        }
        unset($d);
        update_option(self::OPTION, ['deals' => $deals, 'bundles' => $bundles, 'at' => gmdate('c')], false);
        return ['ok' => true, 'deals' => count($deals), 'bundles' => count($bundles)];
    }

    private static function data()
    {
        $d = get_option(self::OPTION, []);
        return is_array($d) ? $d : [];
    }

    /** Base currency → the shopper's currency (same conversion as product prices). */
    public static function here($base)
    {
        $base = (float) $base;
        if (class_exists('OMG_Markets') && OMG_Markets::applies()) {
            $c = OMG_Markets::convert($base);
            return $c === null ? $base : (float) $c;
        }
        return $base;
    }

    private static function floor_of(WC_Product $p, $fallback = null)
    {
        $f = get_post_meta($p->get_id(), '_omg_floor_price', true);
        if (is_numeric($f) && (float) $f > 0) {
            return (float) $f;
        }
        return is_numeric($fallback) ? (float) $fallback : 0.0;
    }

    private static function buyable($p)
    {
        return $p instanceof WC_Product && $p->is_purchasable() && $p->is_in_stock()
            && $p->get_meta('_omg_preorder') !== '1' && $p->get_price() !== '';
    }

    /** The deal shown now: manual deals first (OS sends them first), live, not sold out, buyable. */
    public static function deal()
    {
        $t = time();
        $sold = (array) get_option(self::SOLD, []);
        foreach ((array) (self::data()['deals'] ?? []) as $d) {
            if (strtotime((string) $d['starts_at']) > $t || strtotime((string) $d['ends_at']) <= $t) {
                continue;
            }
            $n = max((int) ($d['sold'] ?? 0), (int) ($sold[$d['id']] ?? 0));
            if (!empty($d['quantity']) && $n >= (int) $d['quantity']) {
                continue;
            }
            $p = wc_get_product((int) $d['wc_id']);
            if (!self::buyable($p)) {
                continue;
            }
            $d['sold'] = $n;
            $d['product'] = $p;
            return $d;
        }
        return null;
    }

    private static function find_deal($id)
    {
        $d = self::deal();
        return $d && $d['id'] === $id ? $d : null;
    }

    private static function bundle($id)
    {
        foreach ((array) (self::data()['bundles'] ?? []) as $b) {
            if ($b['id'] === $id) {
                return $b;
            }
        }
        return null;
    }

    /** Bundles that include this product (first), then bundles shown on one of its categories. */
    private static function bundles_for(WC_Product $p)
    {
        $ids = [$p->get_id()];
        if ($p->is_type('variable')) {
            $ids = array_merge($ids, $p->get_children());
        }
        // The product's categories and all their parents, by slug and by name.
        $slugs = [];
        $names = [];
        $terms = wp_get_post_terms($p->get_id(), 'product_cat');
        foreach (is_wp_error($terms) ? [] : $terms as $t) {
            foreach (array_merge([(int) $t->term_id], array_map('intval', get_ancestors($t->term_id, 'product_cat', 'taxonomy'))) as $tid) {
                $term = get_term($tid, 'product_cat');
                if ($term && !is_wp_error($term)) {
                    $slugs[$term->slug] = true;
                    $names[mb_strtolower(html_entity_decode($term->name, ENT_QUOTES))] = true;
                }
            }
        }
        $own = [];
        $by_cat = [];
        foreach ((array) (self::data()['bundles'] ?? []) as $b) {
            $member = false;
            foreach ($b['items'] as $i) {
                if (in_array((int) $i['wc_id'], $ids, true)) {
                    $member = true;
                    break;
                }
            }
            if ($member) {
                $own[] = $b;
                continue;
            }
            foreach ((array) ($b['categories'] ?? []) as $c) {
                if ((!empty($c['slug']) && isset($slugs[$c['slug']])) || (!empty($c['name']) && isset($names[mb_strtolower($c['name'])]))) {
                    $by_cat[] = $b;
                    break;
                }
            }
        }
        return array_merge($own, $by_cat);
    }

    // ------------------------------------------------------------------ cart

    private static function add($wc_id, array $data)
    {
        $p = wc_get_product((int) $wc_id);
        if (!self::buyable($p)) {
            return false;
        }
        if ($p->is_type('variation')) {
            return WC()->cart->add_to_cart($p->get_parent_id(), 1, $p->get_id(), $p->get_variation_attributes(), $data);
        }
        return WC()->cart->add_to_cart($p->get_id(), 1, 0, [], $data);
    }

    public static function ajax_deal()
    {
        $id = sanitize_text_field(wp_unslash($_POST['deal'] ?? ''));
        $d = self::find_deal($id);
        if (!$d || !function_exists('WC') || !WC()->cart) {
            wp_send_json(['ok' => false, 'message' => __('This deal has ended.', 'omggamer-connector')], 410);
        }
        foreach (WC()->cart->get_cart() as $line) {
            if (($line['omg_deal'] ?? '') === $id) {
                wp_send_json(['ok' => true, 'already' => true]);
            }
        }
        $key = self::add($d['wc_id'], ['omg_deal' => $id]);
        wp_send_json(['ok' => (bool) $key], $key ? 200 : 409);
    }

    public static function ajax_bundle()
    {
        $b = self::bundle(sanitize_text_field(wp_unslash($_POST['bundle'] ?? '')));
        $want = array_map('intval', (array) ($_POST['items'] ?? []));
        if (!$b || !function_exists('WC') || !WC()->cart) {
            wp_send_json(['ok' => false, 'message' => __('This bundle is no longer available.', 'omggamer-connector')], 410);
        }
        $group = wp_generate_uuid4();
        $added = 0;
        foreach ($b['items'] as $i) {
            if (in_array((int) $i['wc_id'], $want, true) && self::add($i['wc_id'], ['omg_bundle' => $b['id'], 'omg_bundle_group' => $group])) {
                $added++;
            }
        }
        wp_send_json(['ok' => $added > 0, 'added' => $added, 'cart' => wc_get_cart_url()], $added ? 200 : 409);
    }

    public static function fees($cart)
    {
        self::$discount = 0.0;
        if ((is_admin() && !wp_doing_ajax()) || !$cart) {
            return;
        }
        $dp = wc_get_price_decimals();
        $deal_done = false;
        $groups = [];
        // The deal is an add-on: its price applies only next to at least one other item.
        $others = 0;
        foreach ($cart->get_cart() as $line) {
            $others += empty($line['omg_deal']) ? 1 : 0;
        }
        foreach ($cart->get_cart() as $line) {
            $p = $line['data'] ?? null;
            if (!$p instanceof WC_Product) {
                continue;
            }
            $unit = (float) $p->get_price();
            if (!empty($line['omg_deal']) && !$deal_done && $others > 0) {
                $d = self::find_deal($line['omg_deal']);
                if ($d && (int) $d['wc_id'] === (int) ($line['variation_id'] ?: $line['product_id'])) {
                    $target = max(self::here($d['price']), self::here(self::floor_of($p, $d['floor'] ?? null)));
                    $off = round($unit - $target, $dp);
                    if ($off > 0) {
                        $cart->add_fee(__('Deal of the day', 'omggamer-connector'), -$off, false);
                        self::$discount += $off;
                        $deal_done = true; // one deal unit per order
                    }
                }
            }
            if (!empty($line['omg_bundle']) && !empty($line['omg_bundle_group'])) {
                $g = $line['omg_bundle_group'];
                $groups[$g]['bundle'] = $line['omg_bundle'];
                $groups[$g]['units'][(int) ($line['variation_id'] ?: $line['product_id'])] = [$unit, self::here(self::floor_of($p))];
            }
        }
        foreach ($groups as $g) {
            $b = self::bundle($g['bundle']);
            if (!$b) {
                continue;
            }
            $count = count($g['units']);
            $pct = $count >= count($b['items']) ? $b['discount_pct'] : ($count >= 2 ? $b['partial_pct'] : 0);
            if ($pct <= 0) {
                continue;
            }
            $sum = array_sum(array_column($g['units'], 0));
            $floor = array_sum(array_column($g['units'], 1));
            $off = round(min($sum * $pct / 100, max(0, $sum - $floor)), $dp);
            if ($off > 0) {
                $cart->add_fee(sprintf(__('Bundle: %s', 'omggamer-connector'), $b['name']), -$off, false);
                self::$discount += $off;
            }
        }
    }

    /** Promotion discounts in this cart (shopper currency): the service fee is worked out after them. */
    public static function discount_total()
    {
        return self::$discount;
    }

    public static function line_meta($item, $cart_item_key, $values, $order)
    {
        if (!empty($values['omg_deal'])) {
            $item->add_meta_data('_omg_deal_id', (string) $values['omg_deal'], true);
        }
        if (!empty($values['omg_bundle'])) {
            $item->add_meta_data('_omg_bundle_id', (string) $values['omg_bundle'], true);
        }
    }

    public static function hidden_meta($keys)
    {
        return array_merge($keys, ['_omg_deal_id', '_omg_bundle_id']);
    }

    public static function count_sold($order_id)
    {
        $order = wc_get_order($order_id);
        if (!$order || $order->get_meta('_omg_deal_counted')) {
            return;
        }
        $sold = (array) get_option(self::SOLD, []);
        $hit = false;
        foreach ($order->get_items() as $item) {
            $id = (string) $item->get_meta('_omg_deal_id');
            if ($id !== '') {
                $sold[$id] = (int) ($sold[$id] ?? 0) + 1; // one deal unit per order
                $hit = true;
            }
        }
        if ($hit) {
            update_option(self::SOLD, array_slice($sold, -200, null, true), false);
            $order->update_meta_data('_omg_deal_counted', 1);
            $order->save();
        }
    }

    // ------------------------------------------------------------------ boxes

    private static function card_data(WC_Product $p)
    {
        $parent = $p->is_type('variation') ? wc_get_product($p->get_parent_id()) : $p;
        $img = wp_get_attachment_image_url($p->get_image_id() ?: ($parent ? $parent->get_image_id() : 0), 'woocommerce_thumbnail');
        return [
            'name' => $parent ? $parent->get_name() : $p->get_name(),
            'url' => $parent ? $parent->get_permalink() : $p->get_permalink(),
            'img' => $img ?: wc_placeholder_img_src(),
            'type' => (string) get_post_meta($parent ? $parent->get_id() : $p->get_id(), '_omg_listing_type', true),
            'price' => (float) wc_get_price_to_display($p),
            'rating' => $parent ? round((float) $parent->get_average_rating(), 1) : 0,
            'reviews' => $parent ? (int) $parent->get_review_count() : 0,
        ];
    }

    public static function cart_box()
    {
        if (!function_exists('is_cart') || !is_cart() || !WC()->cart) {
            return;
        }
        $d = self::deal();
        if (!$d) {
            return;
        }
        $p = $d['product'];
        $c = self::card_data($p);
        $price = max(self::here($d['price']), self::here(self::floor_of($p, $d['floor'] ?? null)));
        if ($price >= $c['price']) {
            return;
        }
        $in_cart = false;
        foreach (WC()->cart->get_cart() as $line) {
            $in_cart = $in_cart || (($line['omg_deal'] ?? '') === $d['id']);
        }
        $pct = (int) round((1 - $price / $c['price']) * 100);
        $qty = (int) ($d['quantity'] ?? 0);
        $left = $qty ? max(0, $qty - (int) $d['sold']) : 0;
        $soldpct = $qty ? (int) round(100 * (int) $d['sold'] / $qty) : 0;
        ?>
<template id="omg-deal-tpl"><section class="omg-deal" aria-label="<?php esc_attr_e('Deal of the day', 'omggamer-connector'); ?>">
  <div class="omg-deal-top">
    <div class="omg-deal-hello"><span class="omg-deal-bolt" aria-hidden="true"><svg width="30" height="30" viewBox="0 0 24 24"><defs><linearGradient id="omgdb" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#ffd25e"/><stop offset="1" stop-color="#f59e0b"/></linearGradient></defs><path fill="url(#omgdb)" d="M13.5 2 4.5 13.5h6.5L9.5 22l10-12.5h-6.6z"/></svg></span>
      <div><p><?php esc_html_e('Hi Gamer!', 'omggamer-connector'); ?></p><h3><?php echo esc_html__('Grab today', 'omggamer-connector') . '&rsquo;' . esc_html__('s limited deal', 'omggamer-connector'); ?></h3></div></div>
    <div class="omg-deal-clock" aria-label="<?php esc_attr_e('Time left', 'omggamer-connector'); ?>"><svg class="omg-deal-watch" width="34" height="34" viewBox="0 0 24 24" fill="none" stroke="#f5c84c" stroke-width="2" stroke-linecap="round" aria-hidden="true"><circle cx="12" cy="14" r="7.5"/><path d="M12 14V10.5M9.5 2.5h5M12 2.5v4M18.5 6.5l1.5-1.5"/></svg>
      <div class="omg-deal-timer" data-end="<?php echo esc_attr((string) strtotime((string) $d['ends_at'])); ?>"><b data-u="h">00</b><i>:</i><b data-u="m">00</b><i>:</i><b data-u="s">00</b><small><?php esc_html_e('Hrs.', 'omggamer-connector'); ?></small><small><?php esc_html_e('Min.', 'omggamer-connector'); ?></small><small><?php esc_html_e('Sec.', 'omggamer-connector'); ?></small></div></div>
  </div>
  <div class="omg-deal-card">
    <a class="omg-deal-img" href="<?php echo esc_url($c['url']); ?>" tabindex="-1" aria-hidden="true"><img src="<?php echo esc_url($c['img']); ?>" alt="" loading="lazy" width="160" height="200"></a>
    <div class="omg-deal-mid">
      <div class="omg-deal-meta"><?php if ($c['type']) : ?><span class="omg-deal-tag"><svg width="14" height="14" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M14.5 2a7.5 7.5 0 0 0-7.1 9.9L2 17.3V22h4.7v-2.4h2.4v-2.4h2.4l1.1-1.1A7.5 7.5 0 1 0 14.5 2zm2.2 6.6a1.6 1.6 0 1 1 0-3.2 1.6 1.6 0 0 1 0 3.2z"/></svg><?php echo esc_html($c['type']); ?></span><?php endif; ?>
        <?php if ($c['reviews'] > 0) : ?><span class="omg-deal-stars" style="--r:<?php echo esc_attr((string) round($c['rating'] / 5 * 100)); ?>%" aria-label="<?php echo esc_attr(sprintf(__('Rated %s out of 5', 'omggamer-connector'), $c['rating'])); ?>"></span><a class="omg-deal-reviews" href="<?php echo esc_url($c['url']); ?>#reviews"><?php echo esc_html(sprintf(_n('%d review', '%d reviews', $c['reviews'], 'omggamer-connector'), $c['reviews'])); ?></a><?php endif; ?></div>
      <a class="omg-deal-name" href="<?php echo esc_url($c['url']); ?>"><?php echo esc_html($c['name']); ?></a>
      <a class="omg-deal-more" href="<?php echo esc_url($c['url']); ?>"><?php esc_html_e('See details', 'omggamer-connector'); ?></a>
    </div>
    <div class="omg-deal-right">
      <?php if (!empty($d['show_counts']) && $qty && $soldpct >= 50) : ?><div class="omg-deal-stock"><span class="omg-deal-bar"><span style="width:<?php echo (int) $soldpct; ?>%"></span></span><p><b><?php echo (int) $soldpct; ?>% <?php esc_html_e('sold', 'omggamer-connector'); ?></b><b><?php echo esc_html(sprintf(_n('%d only left', '%d only left', $left, 'omggamer-connector'), $left)); ?></b></p></div><?php elseif ($qty) : ?><div class="omg-deal-stock omg-deal-stock-few"><b><?php echo esc_html(sprintf(_n('Only %d at this price', 'Only %d at this price', $left, 'omggamer-connector'), $left)); ?></b></div><?php endif; ?>
      <div class="omg-deal-buy">
        <div class="omg-deal-price"><div><s><?php echo wp_kses_post(wc_price($c['price'])); ?></s><em>-<?php echo (int) $pct; ?>%</em></div><strong><?php echo wp_kses_post(wc_price($price)); ?></strong><small><?php esc_html_e('With any other item, one per order', 'omggamer-connector'); ?></small></div>
        <button type="button" class="omg-deal-add" data-deal="<?php echo esc_attr($d['id']); ?>" <?php disabled($in_cart); ?>><svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 4h2l2.4 11.2a1.5 1.5 0 0 0 1.5 1.2h8.6a1.5 1.5 0 0 0 1.5-1.1L21 8H6.2"/><circle cx="9.5" cy="20" r="1.2"/><circle cx="17" cy="20" r="1.2"/></svg><span><?php echo $in_cart ? esc_html__('In your cart', 'omggamer-connector') : esc_html__('Add to cart', 'omggamer-connector'); ?></span></button>
      </div>
    </div>
  </div>
</section></template>
<style id="omg-deal-css">
.omg-deal{--bg:#0b0a12;--panel:#151221;--card:#1c1830;--line:#2a2540;position:relative;margin:0 0 18px;padding:0 12px 12px;border-radius:22px;background:var(--panel);border:1px solid var(--line);color:#f2f0fa;font-family:inherit}
.omg-deal-top{display:flex;align-items:stretch;justify-content:space-between;gap:12px}
.omg-deal-hello{display:flex;align-items:center;gap:14px;padding:16px 6px 14px;min-width:0}.omg-deal-bolt{display:grid;place-items:center;width:52px;height:52px;border-radius:14px;background:rgba(245,200,76,.12);box-shadow:inset 0 0 0 1px rgba(245,200,76,.28);flex:none}
.omg-deal-hello p{margin:0;font-size:14px;color:#a9a2c3}.omg-deal-hello h3{margin:2px 0 0;font-size:22px;line-height:1.2;font-weight:800;color:#fff;letter-spacing:-.01em}
.omg-deal-clock{position:relative;display:flex;align-items:center;gap:12px;margin:-1px -13px 0 0;padding:12px 20px 12px 20px;background:var(--bg);border:1px solid var(--line);border-top:0;border-right:0;border-radius:0 22px 0 22px}
.omg-deal-watch{width:30px;height:30px}
.omg-deal-timer{display:grid;grid-template-columns:repeat(5,auto);column-gap:8px;align-items:center;text-align:center}.omg-deal-timer b{display:inline-block;width:1.45em;font-size:26px;font-weight:800;font-variant-numeric:tabular-nums;color:#fff;line-height:1;text-align:center}.omg-deal-timer i{font-style:normal;font-size:18px;color:#5f587d}.omg-deal-timer small{font-size:11px;color:#8f88a8;grid-row:2;margin-top:4px}.omg-deal-timer small:nth-of-type(1){grid-column:1}.omg-deal-timer small:nth-of-type(2){grid-column:3}.omg-deal-timer small:nth-of-type(3){grid-column:5}
.omg-deal-card{display:grid;grid-template-columns:120px minmax(0,1fr) 270px;gap:18px;align-items:stretch;background:var(--card);border:1px solid var(--line);border-radius:18px;padding:14px}
.omg-deal-img img{display:block;width:120px;height:150px;object-fit:cover;border-radius:12px}
.omg-deal-mid{display:flex;flex-direction:column;align-items:flex-start;gap:8px;min-width:0}
.omg-deal-meta{display:flex;align-items:center;flex-wrap:wrap;gap:10px}.omg-deal-tag{display:inline-flex;align-items:center;gap:6px;font-size:12px;font-weight:700;padding:5px 12px;border-radius:999px;background:rgba(124,58,237,.18);color:#c4b5fd;box-shadow:inset 0 0 0 1px rgba(124,58,237,.45)}
.omg-deal-stars{width:90px;height:16px;background:linear-gradient(90deg,#f5c84c var(--r),#3b3456 var(--r));-webkit-mask:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 100 18'%3E%3Cg%3E%3Cpath id='s' d='M9 1l2.4 5.2 5.6.6-4.2 3.8 1.2 5.6L9 13.4 4 16.2l1.2-5.6L1 6.8l5.6-.6z'/%3E%3Cuse href='%23s' x='20'/%3E%3Cuse href='%23s' x='40'/%3E%3Cuse href='%23s' x='60'/%3E%3Cuse href='%23s' x='80'/%3E%3C/g%3E%3C/svg%3E") center/contain no-repeat;mask:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 100 18'%3E%3Cg%3E%3Cpath id='s' d='M9 1l2.4 5.2 5.6.6-4.2 3.8 1.2 5.6L9 13.4 4 16.2l1.2-5.6L1 6.8l5.6-.6z'/%3E%3Cuse href='%23s' x='20'/%3E%3Cuse href='%23s' x='40'/%3E%3Cuse href='%23s' x='60'/%3E%3Cuse href='%23s' x='80'/%3E%3C/g%3E%3C/svg%3E") center/contain no-repeat}
.omg-deal-reviews{font-size:13px;color:#a9a2c3!important;text-decoration:underline}
.omg-deal-name{font-size:18px;font-weight:700;line-height:1.3;color:#fff!important;text-decoration:none;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}.omg-deal-name:hover{color:#d8b4fe!important}
.omg-deal-more{margin-top:auto;font-size:14px;font-weight:600;color:#e9e5f7!important;border:1px solid #3b3456;border-radius:12px;padding:9px 16px;text-decoration:none;white-space:nowrap}.omg-deal-more:hover{border-color:#7c3aed}
.omg-deal-right{display:flex;flex-direction:column;gap:12px;min-width:0}
.omg-deal-stock{padding:10px 14px;border-radius:12px;background:rgba(245,200,76,.08);box-shadow:inset 0 0 0 1px rgba(245,200,76,.22)}
.omg-deal-bar{display:block;height:8px;border-radius:8px;background:rgba(255,255,255,.08);overflow:hidden}.omg-deal-bar span{display:block;height:100%;border-radius:8px;background:linear-gradient(90deg,#d97706,#f5c84c)}
.omg-deal-stock p{display:flex;justify-content:space-between;gap:12px;margin:6px 0 0;font-size:13px}.omg-deal-stock b{font-weight:600;color:#f5d27a}.omg-deal-stock-few{font-size:14px;text-align:center}
.omg-deal-buy{display:flex;flex-direction:column;align-items:stretch;gap:10px;margin-top:auto}
.omg-deal-price{display:grid;grid-template-columns:auto 1fr;align-items:end;column-gap:10px}.omg-deal-price div{display:flex;align-items:center;gap:6px;grid-column:1/-1}.omg-deal-price s{color:#8f88a8;font-size:14px}.omg-deal-price em{font-style:normal;font-size:12px;font-weight:700;background:rgba(34,197,94,.16);color:#4ade80;border-radius:999px;padding:2px 8px;box-shadow:inset 0 0 0 1px rgba(34,197,94,.4)}
.omg-deal-price strong{font-size:28px;font-weight:800;color:#fff;line-height:1.15}.omg-deal-price small{font-size:11px;color:#8f88a8;align-self:center;text-align:right}
.omg-deal-add{display:inline-flex;align-items:center;justify-content:center;gap:10px;min-height:48px;padding:0 18px;border:0;border-radius:12px;background:linear-gradient(100deg,#7c3aed,#c026d3 55%,#e0115f);color:#fff;font-size:16px;font-weight:700;cursor:pointer;font-family:inherit}.omg-deal-add:hover{filter:brightness(1.08)}.omg-deal-add:focus-visible{outline:2px solid #fff;outline-offset:2px}.omg-deal-add[disabled]{background:#2a2540;color:#b9b3cf;cursor:default;filter:none}
@media (max-width:900px){.omg-deal-card{grid-template-columns:100px minmax(0,1fr)}.omg-deal-img img{width:100px;height:125px}.omg-deal-right{grid-column:1/-1}}
@media (max-width:560px){.omg-deal{padding:0 10px 10px}.omg-deal-top{flex-direction:column;gap:0}.omg-deal-hello h3{font-size:19px}.omg-deal-bolt{width:44px;height:44px}.omg-deal-clock{margin:0 0 10px;border:1px solid var(--line);border-radius:14px;justify-content:center}.omg-deal-timer b{font-size:22px}.omg-deal-card{grid-template-columns:80px minmax(0,1fr);gap:12px}.omg-deal-img img{width:80px;height:100px}.omg-deal-name{font-size:16px}}
</style>
<script id="omg-deal-js">
(function(){
  var nonce = <?php echo wp_json_encode(wp_create_nonce('omg_promo')); ?>, ajax = <?php echo wp_json_encode(admin_url('admin-ajax.php')); ?>;
  function tick(box){ var t = box.querySelector('.omg-deal-timer'); if (!t) return; var end = +t.getAttribute('data-end') * 1000;
    var upd = function(){ var s = Math.max(0, Math.floor((end - Date.now()) / 1000)); if (!s) { box.remove(); return; }
      var h = Math.floor(s / 3600), m = Math.floor(s % 3600 / 60), x = s % 60; var p = function(n){ return (n < 10 ? '0' : '') + n; };
      t.querySelector('[data-u=h]').textContent = p(h); t.querySelector('[data-u=m]').textContent = p(m); t.querySelector('[data-u=s]').textContent = p(x); };
    upd(); setInterval(upd, 1000); }
  function place(){ var main = document.querySelector('.wc-block-cart__main'); if (!main || main.querySelector('.omg-deal')) return; var tpl = document.getElementById('omg-deal-tpl'); if (!tpl) return;
    main.insertBefore(tpl.content.cloneNode(true), main.firstChild); var box = main.querySelector('.omg-deal'); tick(box);
    box.addEventListener('click', function(e){ var b = e.target.closest && e.target.closest('.omg-deal-add'); if (!b || b.disabled) return; b.disabled = true; var lbl = b.querySelector('span') || b; lbl.textContent = 'Adding…';
      var f = new FormData(); f.append('action', 'omg_deal_add'); f.append('nonce', nonce); f.append('deal', b.getAttribute('data-deal'));
      fetch(ajax, {method: 'POST', body: f, credentials: 'same-origin'}).then(function(r){ return r.json(); }).then(function(j){ if (j && j.ok) { location.href = location.pathname; } else { lbl.textContent = (j && j.message) || 'Not available'; } }).catch(function(){ b.disabled = false; lbl.textContent = 'Add to cart'; }); }); }
  function start(){ place(); if (window.MutationObserver) { var mo = new MutationObserver(place); mo.observe(document.body, {childList: true, subtree: true}); setTimeout(function(){ mo.disconnect(); }, 15000); } }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start); else start();
})();
</script>
        <?php
    }

    public static function bundle_box()
    {
        if (!function_exists('is_product') || !is_product()) {
            return;
        }
        $p = wc_get_product(get_queried_object_id());
        if (!$p) {
            return;
        }
        $bundles = self::bundles_for($p);
        if (!$bundles) {
            return;
        }
        $b = null;
        $cards = [];
        foreach ($bundles as $cand) {
            $cards = [];
            foreach ($cand['items'] as $i) {
                $ip = wc_get_product((int) $i['wc_id']);
                if (!self::buyable($ip)) {
                    continue 2; // a bundle is only offered while every item can be bought
                }
                $cards[] = ['id' => (int) $i['wc_id'], 'floor' => self::here(self::floor_of($ip))] + self::card_data($ip);
            }
            $b = $cand;
            break;
        }
        if (!$b) {
            return;
        }
        $dp = wc_get_price_decimals();
        $fmt = ['symbol' => html_entity_decode(get_woocommerce_currency_symbol()), 'dp' => $dp, 'pos' => get_option('woocommerce_currency_pos', 'left')];
        ?>
<template id="omg-bundle-tpl"><section class="omg-pp-card omg-bundle" aria-label="<?php esc_attr_e('Bundle', 'omggamer-connector'); ?>">
  <div class="omg-bundle-items">
  <?php foreach ($cards as $c) : ?>
    <label class="omg-bundle-item"><input type="checkbox" checked value="<?php echo (int) $c['id']; ?>" data-price="<?php echo esc_attr((string) $c['price']); ?>" data-floor="<?php echo esc_attr((string) $c['floor']); ?>"><span class="omg-bundle-check" aria-hidden="true"></span>
      <img src="<?php echo esc_url($c['img']); ?>" alt="" loading="lazy" width="160" height="200"><span class="omg-bundle-name"><?php echo esc_html($c['name']); ?></span><span class="omg-bundle-each"><?php echo wp_kses_post(wc_price($c['price'])); ?></span></label>
  <?php endforeach; ?>
  </div>
  <div class="omg-bundle-side">
    <h3><span aria-hidden="true">&#9670;</span> <?php echo esc_html($b['name'] ?: __('Exclusive bundle', 'omggamer-connector')); ?></h3>
    <p class="omg-bundle-note"></p>
    <div class="omg-bundle-price"><s></s><em></em><strong></strong></div>
    <button type="button" class="omg-bundle-buy" data-bundle="<?php echo esc_attr($b['id']); ?>"><?php esc_html_e('Buy bundle', 'omggamer-connector'); ?> <span class="omg-bundle-n"></span></button>
  </div>
</section></template>
<style id="omg-bundle-css">
html body #omg-dg-main>.omg-bundle{order:4!important}.omg-bundle{display:grid;grid-template-columns:minmax(0,1.3fr) minmax(240px,1fr);gap:18px;border:1px solid #5a2333!important}
.omg-bundle-items{display:grid;grid-template-columns:repeat(auto-fit,minmax(130px,1fr));gap:12px}.omg-bundle-item{position:relative;display:flex;flex-direction:column;gap:8px;border:1px solid #3b2533;border-radius:14px;padding:12px;cursor:pointer;background:#161224}
.omg-bundle-item input{position:absolute;opacity:0;pointer-events:none}.omg-bundle-check{position:absolute;top:10px;left:10px;width:26px;height:26px;border-radius:8px;background:#2a2540;display:grid;place-items:center}.omg-bundle-item input:checked+.omg-bundle-check{background:#e5384f}.omg-bundle-item input:checked+.omg-bundle-check::after{content:"";width:10px;height:5px;border:2px solid #fff;border-top:0;border-right:0;transform:rotate(-45deg) translate(1px,-1px)}.omg-bundle-item input:focus-visible+.omg-bundle-check{outline:2px solid #fff}
.omg-bundle-item img{width:100%;aspect-ratio:4/5;object-fit:cover;border-radius:10px}.omg-bundle-name{font-weight:700;color:#fff;font-size:14px;line-height:1.3}.omg-bundle-each{font-size:13px;color:#b9b3cf}
.omg-bundle-side{background:#1a1730;border-radius:16px;padding:18px;display:flex;flex-direction:column;gap:12px}.omg-bundle-side h3{margin:0;font-size:20px;color:#fff}.omg-bundle-side h3 span{color:#e5384f}.omg-bundle-note{margin:0;font-size:14px;color:#b9b3cf}
.omg-bundle-price{display:flex;flex-wrap:wrap;align-items:baseline;gap:8px;margin-top:auto}.omg-bundle-price s{color:#8f88a8;font-size:14px}.omg-bundle-price em{font-style:normal;font-size:12px;font-weight:700;background:#1f6b3a;color:#bff0cf;border-radius:8px;padding:2px 7px}.omg-bundle-price em:empty{display:none}.omg-bundle-price strong{width:100%;font-size:30px;color:#fff}
.omg-bundle-buy{align-self:flex-start;background:#e5384f;color:#fff;border:0;border-radius:12px;padding:11px 18px;font-weight:700;cursor:pointer;min-height:44px;display:inline-flex;gap:10px;align-items:center}.omg-bundle-n{background:#fff;color:#e5384f;border-radius:999px;min-width:22px;height:22px;display:inline-grid;place-items:center;font-size:12px}.omg-bundle-buy[disabled]{opacity:.6;cursor:default}
@media (max-width:760px){.omg-bundle{grid-template-columns:1fr}}
</style>
<script id="omg-bundle-js">
(function(){
  var nonce = <?php echo wp_json_encode(wp_create_nonce('omg_promo')); ?>, ajax = <?php echo wp_json_encode(admin_url('admin-ajax.php')); ?>;
  var full = <?php echo wp_json_encode((float) $b['discount_pct']); ?>, part = <?php echo wp_json_encode((float) $b['partial_pct']); ?>, fmt = <?php echo wp_json_encode($fmt); ?>;
  function money(v){ var s = v.toFixed(fmt.dp); return fmt.pos.indexOf('right') === 0 ? s + (fmt.pos === 'right_space' ? ' ' : '') + fmt.symbol : fmt.symbol + (fmt.pos === 'left_space' ? ' ' : '') + s; }
  function upd(box){ var boxes = box.querySelectorAll('input[type=checkbox]'), on = [].filter.call(boxes, function(i){ return i.checked; });
    var sum = 0, floor = 0; on.forEach(function(i){ sum += +i.getAttribute('data-price'); floor += +i.getAttribute('data-floor'); });
    var pct = on.length === boxes.length ? full : (on.length >= 2 ? part : 0); var off = Math.min(sum * pct / 100, Math.max(0, sum - floor)); var price = sum - off;
    box.querySelector('.omg-bundle-note').textContent = on.length + ' of ' + boxes.length + ' selected.' + (on.length < boxes.length && full > part ? ' Select all for the biggest discount.' : '');
    box.querySelector('.omg-bundle-price s').textContent = off > 0 ? money(sum) : ''; box.querySelector('.omg-bundle-price em').textContent = off > 0 ? '-' + Math.round(off / sum * 100) + '%' : '';
    box.querySelector('.omg-bundle-price strong').textContent = money(price); box.querySelector('.omg-bundle-n').textContent = on.length; box.querySelector('.omg-bundle-buy').disabled = on.length < 1; }
  function place(){ if (document.querySelector('.omg-bundle')) return; var tpl = document.getElementById('omg-bundle-tpl'); if (!tpl) return;
    var before = document.getElementById('omg-dg-offers'), hero = document.getElementById('omg-dg-hero'), slot = document.getElementById('omg-dg-tabs-slot');
    if (before && before.parentNode) { before.parentNode.insertBefore(tpl.content.cloneNode(true), before); } else if (hero && hero.parentNode) { hero.parentNode.insertBefore(tpl.content.cloneNode(true), hero.nextSibling); } else if (slot) { slot.parentNode.insertBefore(tpl.content.cloneNode(true), slot); } else { return; }
    var box = document.querySelector('.omg-bundle'); upd(box);
    box.addEventListener('change', function(){ upd(box); });
    box.querySelector('.omg-bundle-buy').addEventListener('click', function(){ var b = this; b.disabled = true;
      var f = new FormData(); f.append('action', 'omg_bundle_add'); f.append('nonce', nonce); f.append('bundle', b.getAttribute('data-bundle'));
      [].forEach.call(box.querySelectorAll('input:checked'), function(i){ f.append('items[]', i.value); });
      fetch(ajax, {method: 'POST', body: f, credentials: 'same-origin'}).then(function(r){ return r.json(); }).then(function(j){ if (j && j.ok) { location.href = j.cart; } else { b.disabled = false; alert((j && j.message) || 'Could not add the bundle.'); } }).catch(function(){ b.disabled = false; }); }); }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', place); else place();
})();
</script>
        <?php
    }
}
