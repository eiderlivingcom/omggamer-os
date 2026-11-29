<?php
if (!defined('ABSPATH')) {
    exit;
}

/**
 * Orders:
 * - When an order is paid, its OMGGamer items are sent to OMGGamer OS (signed). Failures retry via WP-Cron.
 * - OMGGamer OS delivers keys to /orders/deliver; they are saved on the order items (shown in My Account and
 *   in the "Completed order" email) and the order is completed when every OMGGamer item has its keys.
 * - OMGGamer OS adds private notes (and may put an order on hold) through /orders/note.
 * Existing orders and order statuses are never changed except by these explicit calls.
 */
class OMG_Connector_Orders
{
    const KEY_META = '_omg_keys';

    public static function init()
    {
        add_action('woocommerce_payment_complete', [__CLASS__, 'on_paid']);
        add_action('woocommerce_order_status_processing', [__CLASS__, 'on_paid']);
        add_action('omg_connector_send_order', [__CLASS__, 'send']);
        add_action('woocommerce_order_item_meta_end', [__CLASS__, 'show_keys'], 10, 3);
    }

    public static function on_paid($order_id)
    {
        if (get_option('omg_connector_storefront', '') === '') {
            return;
        }
        $order = wc_get_order($order_id);
        if (!$order || $order->get_meta('_omg_sent_at')) {
            return;
        }
        self::send($order_id);
    }

    private static function payload($order)
    {
        $items = [];
        foreach ($order->get_items() as $item_id => $item) {
            $product_id = $item->get_variation_id() ?: $item->get_product_id();
            $variant = (string) get_post_meta($product_id, '_omg_variant_id', true);
            if ($variant === '') {
                continue;
            }
            $items[] = [
                'item_id' => (string) $item_id,
                'name' => $item->get_name(),
                'variant_id' => $variant,
                'product_external_id' => (string) get_post_meta($item->get_product_id(), '_omg_external_id', true),
                'quantity' => (int) $item->get_quantity(),
                'line_total' => wc_format_decimal($item->get_total(), 2),
            ];
            foreach (['deal_id' => '_omg_deal_id', 'bundle_id' => '_omg_bundle_id'] as $k => $meta) {
                if ((string) $item->get_meta($meta) !== '') {
                    $items[count($items) - 1][$k] = (string) $item->get_meta($meta);
                }
            }
            $pre = class_exists('OMG_Connector_Preorders') ? OMG_Connector_Preorders::payload_for($item) : null;
            if ($pre) {
                $items[count($items) - 1]['preorder'] = $pre;
            }
        }
        $is_pre = (bool) array_filter($items, static function ($i) { return isset($i['preorder']); });
        return [
            'order_id' => (string) $order->get_id(),
            'number' => (string) $order->get_order_number(),
            'status' => $order->get_status(),
            'currency' => $order->get_currency(),
            'total' => wc_format_decimal($order->get_total(), 2),
            'items' => $items,
            'details' => self::details($order),
            // Pre-orders (connector 1.10): a deposit order is never fulfilled; a balance order says what it pays.
            'preorder' => $is_pre,
            'preorder_balance_for' => (string) ($order->get_meta('_omg_preorder_balance_for') ?: ''),
        ];
    }

    /**
     * Who bought, from where and how: shown on the order in OMGGamer OS (staff only). Also served on
     * GET /orders/{id}/details so orders sent before this existed can be filled in.
     */
    public static function details($order)
    {
        $meta = function ($key) use ($order) {
            $v = $order->get_meta($key);
            return is_scalar($v) ? (string) $v : '';
        };
        $paid = $order->get_date_paid();
        $created = $order->get_date_created();
        $coupons = [];
        foreach ($order->get_coupon_codes() as $code) {
            $coupons[] = (string) $code;
        }
        $fees = [];
        foreach ($order->get_fees() as $fee) {
            $fees[] = ['name' => $fee->get_name(), 'total' => wc_format_decimal($fee->get_total(), 2)];
        }
        $other = [];
        foreach ($order->get_items() as $item) {
            $pid = $item->get_variation_id() ?: $item->get_product_id();
            if ((string) get_post_meta($pid, '_omg_variant_id', true) === '') {
                $other[] = ['name' => $item->get_name(), 'quantity' => (int) $item->get_quantity(), 'total' => wc_format_decimal($item->get_total(), 2)];
            }
        }
        $user = $order->get_customer_id() ? get_userdata($order->get_customer_id()) : null;
        return [
            'customer' => [
                'id' => (int) $order->get_customer_id(),
                'name' => trim($order->get_billing_first_name() . ' ' . $order->get_billing_last_name()),
                'email' => $order->get_billing_email(),
                'phone' => $order->get_billing_phone(),
                'company' => $order->get_billing_company(),
                'registered' => $user ? gmdate('c', strtotime($user->user_registered)) : null,
                'orders' => $order->get_customer_id() ? (int) wc_get_customer_order_count($order->get_customer_id()) : null,
            ],
            'billing' => [
                'address_1' => $order->get_billing_address_1(),
                'address_2' => $order->get_billing_address_2(),
                'city' => $order->get_billing_city(),
                'state' => $order->get_billing_state(),
                'postcode' => $order->get_billing_postcode(),
                'country' => $order->get_billing_country(),
            ],
            'client' => [
                'ip' => $order->get_customer_ip_address(),
                'user_agent' => $order->get_customer_user_agent(),
                'device' => $meta('_wc_order_attribution_device_type'),
                'created_via' => $order->get_created_via(),
                'geo_country' => $meta('_omg_geo_country'),
            ],
            'payment' => [
                'method' => $order->get_payment_method(),
                'method_title' => $order->get_payment_method_title(),
                'transaction_id' => $order->get_transaction_id(),
                'paid_at' => $paid ? $paid->date('c') : null,
                'fee' => $meta('_stripe_fee'),
                'net' => $meta('_stripe_net'),
                'fee_currency' => strtoupper($meta('_stripe_currency')),
            ],
            'totals' => [
                'subtotal' => wc_format_decimal($order->get_subtotal(), 2),
                'discount' => wc_format_decimal($order->get_total_discount(), 2),
                'tax' => wc_format_decimal($order->get_total_tax(), 2),
                'fees' => $fees,
                'coupons' => $coupons,
                'other_items' => $other,
            ],
            'attribution' => [
                'source_type' => $meta('_wc_order_attribution_source_type'),
                'utm_source' => $meta('_wc_order_attribution_utm_source'),
                'utm_medium' => $meta('_wc_order_attribution_utm_medium'),
                'utm_campaign' => $meta('_wc_order_attribution_utm_campaign'),
                'referrer' => $meta('_wc_order_attribution_referrer'),
                'entry_page' => $meta('_wc_order_attribution_session_entry'),
                'pages_viewed' => $meta('_wc_order_attribution_session_pages'),
                'visits' => $meta('_wc_order_attribution_session_count'),
            ],
            'created_at' => $created ? $created->date('c') : null,
            'customer_note' => $order->get_customer_note(),
            'admin_url' => $order->get_edit_order_url(),
        ];
    }

    /** GET /orders/{id}/details */
    public static function order_details($order_id)
    {
        $order = wc_get_order((int) $order_id);
        if (!$order) {
            return new WP_Error('omg_not_found', 'Order not found.', ['status' => 404]);
        }
        return ['ok' => true, 'details' => self::details($order)];
    }

    public static function send($order_id)
    {
        $order = wc_get_order($order_id);
        if (!$order) {
            return;
        }
        $payload = self::payload($order);
        if (!$payload['items']) {
            return; // no OMGGamer items in this order
        }
        $body = wp_json_encode($payload);
        $base = rtrim((string) get_option('omg_connector_os_url', 'https://os.omggamer.com'), '/');
        $code = rawurlencode((string) get_option('omg_connector_storefront', ''));
        $ts = (string) time();
        $res = wp_remote_post("{$base}/api/v1/webhooks/storefronts/{$code}/orders", [
            'timeout' => 15,
            'headers' => [
                'Content-Type' => 'application/json',
                'X-OMG-Timestamp' => $ts,
                'X-OMG-Signature' => hash_hmac('sha256', $ts . '.' . $body, (string) get_option('omg_connector_secret', '')),
            ],
            'body' => $body,
        ]);
        if (!is_wp_error($res) && wp_remote_retrieve_response_code($res) === 200) {
            $order->update_meta_data('_omg_sent_at', gmdate('c'));
            $order->save();
            $order->add_order_note('Sent to OMGGamer OS for fulfilment.');
            return;
        }
        $tries = (int) $order->get_meta('_omg_send_attempts') + 1;
        $order->update_meta_data('_omg_send_attempts', $tries);
        $order->save();
        if ($tries <= 10) {
            wp_schedule_single_event(time() + min(3600, 60 * $tries * $tries), 'omg_connector_send_order', [$order_id]);
        } else {
            $order->add_order_note('Could not reach OMGGamer OS after 10 attempts. Fulfil this order by hand or resend it.');
        }
    }

    /** POST /orders/deliver {order_id, items:[{item_id, keys:[{type, serial}]}]} */
    public static function deliver(array $data)
    {
        $order = wc_get_order((int) ($data['order_id'] ?? 0));
        if (!$order) {
            return new WP_Error('omg_not_found', 'Order not found.', ['status' => 404]);
        }
        $added = 0;
        foreach ((array) ($data['items'] ?? []) as $row) {
            $item = $order->get_item((int) ($row['item_id'] ?? 0));
            if (!$item) {
                continue;
            }
            $stored = $item->get_meta(self::KEY_META, true);
            $stored = is_array($stored) ? $stored : [];
            $seen = array_flip(array_map(function ($k) { return md5($k['serial'] ?? ''); }, $stored));
            foreach ((array) ($row['keys'] ?? []) as $key) {
                $serial = (string) ($key['serial'] ?? '');
                if ($serial === '' || isset($seen[md5($serial)])) {
                    continue; // already delivered (idempotent)
                }
                $stored[] = ['type' => sanitize_text_field($key['type'] ?? 'text/plain'), 'serial' => $serial];
                $seen[md5($serial)] = true;
                $added++;
            }
            $item->update_meta_data(self::KEY_META, $stored);
            $item->save();
        }
        $complete = true;
        foreach ($order->get_items() as $item) {
            $pid = $item->get_variation_id() ?: $item->get_product_id();
            if (get_post_meta($pid, '_omg_variant_id', true) === '') {
                continue;
            }
            $have = $item->get_meta(self::KEY_META, true);
            if (count(is_array($have) ? $have : []) < (int) $item->get_quantity()) {
                $complete = false;
            }
        }
        if ($added) {
            $order->add_order_note(sprintf('OMGGamer OS delivered %d key(s).', $added));
        }
        if ($complete && !$order->has_status('completed')) {
            $order->update_status('completed', 'All keys delivered by OMGGamer OS.');
        }
        return ['ok' => true, 'added' => $added, 'complete' => $complete];
    }

    /** POST /orders/note {order_id, note, status?} — status limited to on-hold / processing / cancelled. */
    public static function note(array $data)
    {
        $order = wc_get_order((int) ($data['order_id'] ?? 0));
        if (!$order) {
            return new WP_Error('omg_not_found', 'Order not found.', ['status' => 404]);
        }
        $note = sanitize_textarea_field((string) ($data['note'] ?? ''));
        if ($note !== '') {
            $order->add_order_note($note);
        }
        $status = (string) ($data['status'] ?? '');
        if (in_array($status, ['on-hold', 'processing', 'cancelled'], true) && !$order->has_status(['completed', 'refunded'])) {
            $order->update_status($status);
        }
        return ['ok' => true];
    }

    /** Show keys under each item (order received page, My Account, emails). */
    public static function show_keys($item_id, $item, $order)
    {
        // No keys yet is an empty string, not an array: keep only real key records.
        $raw = $item->get_meta(self::KEY_META, true);
        $keys = array_values(array_filter(is_array($raw) ? $raw : [], static function ($k) {
            return is_array($k) && isset($k['serial']) && $k['serial'] !== '';
        }));
        if (!$keys || !$order || !$order->has_status(['completed', 'processing'])) {
            return;
        }
        echo '<div class="omg-keys" style="margin-top:6px">';
        foreach ($keys as $key) {
            $type = (string) ($key['type'] ?? 'text/plain');
            if (strpos($type, 'image/') === 0) {
                echo '<img alt="' . esc_attr__('Key', 'omggamer-connector') . '" style="max-width:320px;display:block;margin:4px 0" src="data:' . esc_attr($type) . ';base64,' . esc_attr($key['serial']) . '">';
            } else {
                echo '<div><strong>' . esc_html__('Key:', 'omggamer-connector') . '</strong> <code style="user-select:all">' . esc_html($key['serial']) . '</code></div>';
            }
        }
        echo '</div>';
    }
}
