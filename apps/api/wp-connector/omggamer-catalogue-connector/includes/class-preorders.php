<?php
/**
 * Pre-orders. An OMGGamer option that no supplier has in stock is sold for a 10% deposit of its last price:
 * OMGGamer OS sends `preorder_price`, and the option is put "on backorder" with the _omg_preorder flag.
 *
 * - The deposit is 10% of the price shown to the shopper (after market currency conversion), so it is
 *   exactly a tenth of what they see. Pre-orders need an account and are checked out on their own.
 * - OMGGamer OS never fulfils the deposit order. When stock is back, staff press Notify: this plugin creates
 *   a balance order for the rest (pay link by email and on the customer's account) and that order is
 *   fulfilled like any other.
 * - Instead of paying, the customer (or staff, or OS after 7 days) can move the deposit to the OMG balance
 *   (OMG_Wallet) or take it as a gift code.
 */

if (!defined('ABSPATH')) {
    exit;
}

class OMG_Connector_Preorders
{
    const RATE = 0.10;
    const FLAG = '_omg_preorder';

    /** @var array<int, float> full price (shopper currency) per product object, from the price filter */
    private static $full = [];

    public static function init()
    {
        add_filter('woocommerce_product_single_add_to_cart_text', [__CLASS__, 'button_text'], 20, 2);
        add_filter('woocommerce_product_add_to_cart_text', [__CLASS__, 'button_text'], 20, 2);
        add_filter('woocommerce_get_availability_text', [__CLASS__, 'availability'], 20, 2);
        add_filter('woocommerce_get_availability_class', [__CLASS__, 'availability_class'], 20, 2);
        add_filter('woocommerce_add_to_cart_validation', [__CLASS__, 'validate_add'], 20, 4);
        add_filter('woocommerce_add_cart_item', [__CLASS__, 'mark_item'], 20);
        add_filter('woocommerce_get_cart_item_from_session', [__CLASS__, 'mark_item'], 20);
        add_action('woocommerce_before_calculate_totals', [__CLASS__, 'mark_cart'], 20);
        add_filter('woocommerce_product_get_price', [__CLASS__, 'deposit_price'], 100, 2);
        add_filter('woocommerce_product_variation_get_price', [__CLASS__, 'deposit_price'], 100, 2);
        add_filter('woocommerce_get_item_data', [__CLASS__, 'cart_note'], 20, 2);
        add_action('woocommerce_check_cart_items', [__CLASS__, 'check_cart'], 5);
        add_action('woocommerce_checkout_create_order_line_item', [__CLASS__, 'line_meta'], 20, 4);
        add_filter('woocommerce_order_item_display_meta_key', [__CLASS__, 'meta_label'], 20, 2);
        add_filter('woocommerce_hidden_order_itemmeta', [__CLASS__, 'hidden_meta']);
        add_action('woocommerce_order_status_processing', [__CLASS__, 'on_paid'], 20);
        add_action('woocommerce_payment_complete', [__CLASS__, 'on_paid'], 20);
        add_action('omg_account_order_top', [__CLASS__, 'account_panel']);
        add_action('template_redirect', [__CLASS__, 'account_post'], 15);
    }

    // ------------------------------------------------------------------ product

    public static function is_preorder($product)
    {
        return $product instanceof WC_Product && $product->get_meta(self::FLAG) === '1'
            && $product->get_stock_status() === 'onbackorder';
    }

    public static function button_text($text, $product = null)
    {
        return self::is_preorder($product) ? __('Pre-order', 'omggamer-connector') : $text;
    }

    public static function availability($text, $product)
    {
        if (!self::is_preorder($product)) {
            return $text;
        }
        $price = (float) wc_get_price_to_display($product);
        return sprintf(
            /* translators: %s: deposit amount */
            __('Out of stock right now. Pre-order for %s (10%%) and pay the rest when it is back in stock.', 'omggamer-connector'),
            wp_strip_all_tags(wc_price(round($price * self::RATE, wc_get_price_decimals())))
        );
    }

    public static function availability_class($class, $product)
    {
        return self::is_preorder($product) ? 'available-on-backorder omg-preorder' : $class;
    }

    // ------------------------------------------------------------------ cart

    private static function cart_kinds()
    {
        $pre = 0;
        $other = 0;
        if (function_exists('WC') && WC()->cart) {
            foreach (WC()->cart->get_cart() as $line) {
                self::is_preorder($line['data'] ?? null) ? $pre++ : $other++;
            }
        }
        return [$pre, $other];
    }

    public static function validate_add($passed, $product_id, $qty = 1, $variation_id = 0)
    {
        if (!$passed) {
            return $passed;
        }
        $product = wc_get_product($variation_id ?: $product_id);
        [$pre, $other] = self::cart_kinds();
        if (self::is_preorder($product)) {
            if (!is_user_logged_in()) {
                wc_add_notice(__('Please log in or create an account to pre-order. Your deposit and the balance are kept on your account.', 'omggamer-connector'), 'error');
                return false;
            }
            if ($other) {
                wc_add_notice(__('Pre-orders are checked out on their own. Please finish or empty your cart first.', 'omggamer-connector'), 'error');
                return false;
            }
        } elseif ($pre) {
            wc_add_notice(__('Your cart has a pre-order, which is checked out on its own. Please finish that first.', 'omggamer-connector'), 'error');
            return false;
        }
        return $passed;
    }

    /** Cart lines of pre-order options are priced at the deposit (see deposit_price). */
    public static function mark_item($item)
    {
        if (isset($item['data']) && self::is_preorder($item['data'])) {
            $item['data']->add_meta_data('_omg_preorder_cart', '1', true);
        }
        return $item;
    }

    public static function mark_cart($cart)
    {
        foreach ($cart->get_cart() as $key => $item) {
            self::mark_item($item);
        }
    }

    public static function deposit_price($price, $product)
    {
        if ($price === '' || $price === null || !$product instanceof WC_Product || $product->get_meta('_omg_preorder_cart') !== '1') {
            return $price;
        }
        if (!self::is_preorder($product)) {
            return $price; // back in stock while in the cart: full price
        }
        self::$full[spl_object_id($product)] = (float) $price;
        return (string) round((float) $price * self::RATE, wc_get_price_decimals());
    }

    private static function full_of($product)
    {
        $id = spl_object_id($product);
        if (!isset(self::$full[$id])) {
            $product->get_price(); // runs deposit_price, which records it
        }
        return self::$full[$id] ?? null;
    }

    public static function cart_note($data, $item)
    {
        $p = $item['data'] ?? null;
        if (!self::is_preorder($p) || $p->get_meta('_omg_preorder_cart') !== '1') {
            return $data;
        }
        $full = self::full_of($p);
        if ($full === null) {
            return $data;
        }
        $deposit = round($full * self::RATE, wc_get_price_decimals());
        $data[] = [
            'key' => __('Pre-order', 'omggamer-connector'),
            'value' => sprintf(
                /* translators: 1: deposit, 2: full price, 3: balance */
                __('%1$s now (10%% of %2$s); %3$s when it is back in stock', 'omggamer-connector'),
                wp_strip_all_tags(wc_price($deposit)),
                wp_strip_all_tags(wc_price($full)),
                wp_strip_all_tags(wc_price($full - $deposit))
            ),
        ];
        return $data;
    }

    public static function check_cart()
    {
        [$pre, $other] = self::cart_kinds();
        if (!$pre) {
            return;
        }
        if (!is_user_logged_in()) {
            wc_add_notice(__('Please log in or create an account to pre-order.', 'omggamer-connector'), 'error');
        }
        if ($other) {
            wc_add_notice(__('Pre-orders are checked out on their own. Please remove the other items or the pre-order.', 'omggamer-connector'), 'error');
        }
    }

    public static function line_meta($item, $cart_item_key, $values, $order)
    {
        $p = $values['data'] ?? null;
        if (!self::is_preorder($p) || $p->get_meta('_omg_preorder_cart') !== '1') {
            return;
        }
        $full = self::full_of($p);
        if ($full === null) {
            return;
        }
        $dp = wc_get_price_decimals();
        $deposit = round($full * self::RATE, $dp);
        $item->add_meta_data(self::FLAG, '1', true);
        $item->add_meta_data('_omg_preorder_full', wc_format_decimal($full, $dp), true);
        $item->add_meta_data('_omg_preorder_deposit', wc_format_decimal($deposit, $dp), true);
        $item->add_meta_data('_omg_preorder_full_base', wc_format_decimal((float) $p->get_price('edit'), 4), true);
        $item->add_meta_data('_omg_preorder_state', 'waiting', true);
        $item->add_meta_data('omg_preorder_note', sprintf(
            /* translators: 1: deposit, 2: balance */
            __('%1$s deposit paid; %2$s due when it is back in stock', 'omggamer-connector'),
            wp_strip_all_tags(wc_price($deposit, ['currency' => $order->get_currency()])),
            wp_strip_all_tags(wc_price($full - $deposit, ['currency' => $order->get_currency()]))
        ), true);
    }

    public static function meta_label($key, $meta)
    {
        return $key === 'omg_preorder_note' ? __('Pre-order', 'omggamer-connector') : $key;
    }

    public static function hidden_meta($keys)
    {
        return array_merge($keys, [
            self::FLAG, '_omg_preorder_full', '_omg_preorder_deposit', '_omg_preorder_full_base', '_omg_preorder_state',
            '_omg_preorder_balance_order', '_omg_preorder_gift', '_omg_preorder_credited', '_omg_preorder_cart',
        ]);
    }

    // ------------------------------------------------------------------ order helpers

    /** @return WC_Order_Item_Product[] pre-order lines of an order */
    public static function lines($order)
    {
        $out = [];
        foreach ($order->get_items() as $id => $item) {
            if ($item->get_meta(self::FLAG) === '1') {
                $out[$id] = $item;
            }
        }
        return $out;
    }

    /** The `preorder` block OMGGamer OS gets for a line, or null. */
    public static function payload_for($item)
    {
        if ($item->get_meta(self::FLAG) !== '1') {
            return null;
        }
        return [
            'full_price' => wc_format_decimal($item->get_meta('_omg_preorder_full'), 2),
            'deposit' => wc_format_decimal($item->get_meta('_omg_preorder_deposit'), 2),
        ];
    }

    public static function on_paid($order_id)
    {
        $order = wc_get_order($order_id);
        if (!$order) {
            return;
        }
        if (self::lines($order) && !$order->get_meta('_omg_preorder_noted')) {
            $order->update_meta_data('_omg_preorder_noted', 1);
            $order->add_order_note(__('Pre-order: deposit paid. OMGGamer OS creates the balance payment when a supplier has stock again.', 'omggamer-connector'));
            $order->save();
        }
        // A balance order paid: the deposit order is settled.
        $for = (int) $order->get_meta('_omg_preorder_balance_for');
        if ($for && ($deposit = wc_get_order($for))) {
            foreach (self::lines($deposit) as $item) {
                if ((int) $item->get_meta('_omg_preorder_balance_order') === (int) $order->get_id()) {
                    $item->update_meta_data('_omg_preorder_state', 'balance_paid');
                    $item->save();
                }
            }
            if (!$deposit->has_status('completed')) {
                $deposit->update_status('completed', sprintf(__('Pre-order balance paid in order #%s; the key is delivered there.', 'omggamer-connector'), $order->get_order_number()));
            }
        }
    }

    private static function find($order_id, $item_id)
    {
        $order = wc_get_order((int) $order_id);
        if (!$order) {
            return new WP_Error('omg_not_found', 'Order not found.', ['status' => 404]);
        }
        $item = $order->get_item((int) $item_id);
        if (!$item || $item->get_meta(self::FLAG) !== '1') {
            return new WP_Error('omg_not_preorder', 'That order line is not a pre-order.', ['status' => 404]);
        }
        return [$order, $item];
    }

    private static function settled($item)
    {
        return in_array((string) $item->get_meta('_omg_preorder_state'), ['balance_paid', 'wallet', 'gift_card'], true);
    }

    /** Deposit actually paid for the line (order currency, incl. tax) and the same in the store's base currency. */
    private static function deposit_amounts($item)
    {
        $paid = (float) $item->get_total() + (float) $item->get_total_tax();
        $full = (float) $item->get_meta('_omg_preorder_full');
        $base_full = (float) $item->get_meta('_omg_preorder_full_base');
        $base = $full > 0 && $base_full > 0 ? $paid * $base_full / $full : $paid;
        return [round($paid, 2), round($base, 4)];
    }

    private static function plain($amount, $currency)
    {
        return trim(html_entity_decode(wp_strip_all_tags(wc_price((float) $amount, ['currency' => $currency])), ENT_QUOTES, 'UTF-8'));
    }

    private static function cancel_balance($item, $why)
    {
        $bid = (int) $item->get_meta('_omg_preorder_balance_order');
        if ($bid && ($b = wc_get_order($bid)) && $b->has_status(['pending', 'failed', 'on-hold'])) {
            $b->update_status('cancelled', $why);
        }
    }

    private static function mail($order, $subject, $heading, $html, $kind = '', array $data = [])
    {
        // The store theme may send its own design ("OMGGamer emails"); otherwise the standard one below.
        if ($kind !== '' && apply_filters('omg_preorder_email', false, $order, $kind, $data)) {
            return true;
        }
        $to = $order->get_billing_email();
        if (!$to || !function_exists('WC')) {
            return false;
        }
        $mailer = WC()->mailer();
        return (bool) $mailer->send($to, $subject, $mailer->wrap_message($heading, $html), "Content-Type: text/html\r\n");
    }

    // ------------------------------------------------------------------ actions (OMGGamer OS and the customer)

    /** Create (or reuse) the balance order and email the pay link. */
    public static function balance($order_id, $item_id, $due = '')
    {
        $found = self::find($order_id, $item_id);
        if (is_wp_error($found)) {
            return $found;
        }
        [$order, $item] = $found;
        if (self::settled($item)) {
            return new WP_Error('omg_settled', 'This pre-order is already settled.', ['status' => 409]);
        }
        $b = null;
        $bid = (int) $item->get_meta('_omg_preorder_balance_order');
        if ($bid && ($old = wc_get_order($bid)) && $old->has_status(['pending', 'failed', 'on-hold'])) {
            $b = $old;
        }
        if (!$b) {
            $product = $item->get_product();
            if (!$product) {
                return new WP_Error('omg_no_product', 'The pre-ordered product no longer exists.', ['status' => 409]);
            }
            $qty = max(1, (int) $item->get_quantity());
            $full = (float) $item->get_meta('_omg_preorder_full');
            $paid = (float) $item->get_total();
            $balance = round($full * $qty - $paid, wc_get_price_decimals());
            if ($balance <= 0) {
                return new WP_Error('omg_nothing_due', 'Nothing is left to pay on this pre-order.', ['status' => 409]);
            }
            $b = wc_create_order(['customer_id' => $order->get_customer_id(), 'created_via' => 'omg-preorder']);
            if (is_wp_error($b)) {
                return $b;
            }
            $b->set_currency($order->get_currency());
            $b->set_address($order->get_address('billing'), 'billing');
            $b->add_product($product, $qty, ['subtotal' => $balance, 'total' => $balance]);
            $b->update_meta_data('_omg_preorder_balance_for', $order->get_id());
            if ($due) {
                $b->update_meta_data('_omg_preorder_due', sanitize_text_field($due));
            }
            $b->calculate_totals(false);
            $b->set_status('pending');
            $b->add_order_note(sprintf(__('Balance of pre-order #%s.', 'omggamer-connector'), $order->get_order_number()));
            $b->save();
            $item->update_meta_data('_omg_preorder_balance_order', $b->get_id());
        }
        $item->update_meta_data('_omg_preorder_state', 'notified');
        $item->save();
        $pay = $b->get_checkout_payment_url();
        $when = $due ? date_i18n(get_option('date_format'), strtotime($due)) : '';
        $emailed = self::mail(
            $order,
            sprintf(__('%s is in stock: complete your pre-order', 'omggamer-connector'), $item->get_name()),
            __('Your pre-order is in stock', 'omggamer-connector'),
            '<p>' . sprintf(esc_html__('Good news: %s is available again.', 'omggamer-connector'), '<strong>' . esc_html($item->get_name()) . '</strong>') . '</p>'
            . '<p>' . sprintf(esc_html__('Pay the remaining %1$s%2$s to get your key.', 'omggamer-connector'), wp_kses_post(wc_price($b->get_total(), ['currency' => $b->get_currency()])), $when ? ' ' . sprintf(esc_html__('by %s', 'omggamer-connector'), esc_html($when)) : '') . '</p>'
            . '<p><a href="' . esc_url($pay) . '" style="font-weight:600">' . esc_html__('Pay the balance', 'omggamer-connector') . '</a></p>'
            . '<p>' . esc_html__('Rather not? On your order page you can move your deposit to your OMG balance or take it as a gift code. If the balance is not paid in time, your deposit is added to your OMG balance.', 'omggamer-connector') . '</p>',
            'ready',
            [
                'balance' => self::plain($b->get_total(), $b->get_currency()),
                'full_price' => self::plain((float) $item->get_meta('_omg_preorder_full') * max(1, (int) $item->get_quantity()), $order->get_currency()),
                'deposit' => self::plain(self::deposit_amounts($item)[0], $order->get_currency()),
                'pay_by_date' => $when ?: __('the date shown on your order', 'omggamer-connector'),
                'pay_url' => $pay,
            ]
        );
        $order->add_order_note(sprintf(__('Pre-order: balance order #%1$s created; customer %2$s.', 'omggamer-connector'), $b->get_order_number(), $emailed ? 'emailed' : 'NOT emailed (mail failed)'));
        return ['ok' => true, 'balance_order_id' => (string) $b->get_id(), 'pay_url' => $pay, 'emailed' => $emailed];
    }

    /** Deposit → OMG balance (customer accounts only). */
    public static function wallet($order_id, $item_id, $reason = '')
    {
        $found = self::find($order_id, $item_id);
        if (is_wp_error($found)) {
            return $found;
        }
        [$order, $item] = $found;
        if ($item->get_meta('_omg_preorder_state') === 'wallet') {
            return ['ok' => true, 'credited' => (string) $item->get_meta('_omg_preorder_credited'), 'already' => true];
        }
        if (self::settled($item)) {
            return new WP_Error('omg_settled', 'This pre-order is already settled.', ['status' => 409]);
        }
        if (!class_exists('OMG_Wallet')) {
            return new WP_Error('omg_no_wallet', 'The OMG balance (OMGGamer Account plugin) is not active.', ['status' => 501]);
        }
        $uid = (int) $order->get_customer_id();
        if (!$uid) {
            return new WP_Error('omg_guest', 'This pre-order was placed without an account; use a gift code instead.', ['status' => 409]);
        }
        [$paid, $base] = self::deposit_amounts($item);
        OMG_Wallet::add($uid, $base, 'preorder', sprintf('Pre-order #%s deposit', $order->get_order_number()), 'preorder:' . $order->get_id() . ':' . $item->get_id());
        self::cancel_balance($item, __('Pre-order deposit moved to the OMG balance.', 'omggamer-connector'));
        $item->update_meta_data('_omg_preorder_state', 'wallet');
        $item->update_meta_data('_omg_preorder_credited', wc_format_decimal($base, 2) . ' ' . OMG_Wallet::base());
        $item->save();
        $order->add_order_note(sprintf(__('Pre-order deposit %1$s moved to the OMG balance. %2$s', 'omggamer-connector'), wp_strip_all_tags(wc_price($paid, ['currency' => $order->get_currency()])), sanitize_text_field($reason)));
        if (!$order->has_status('completed')) {
            $order->update_status('completed');
        }
        self::mail(
            $order,
            __('Your pre-order deposit is in your OMG balance', 'omggamer-connector'),
            __('Deposit added to your balance', 'omggamer-connector'),
            '<p>' . sprintf(esc_html__('We added your %1$s deposit for %2$s to your OMG balance. You can spend it on any order.', 'omggamer-connector'), wp_kses_post(wc_price($paid, ['currency' => $order->get_currency()])), esc_html($item->get_name())) . '</p>',
            'wallet',
            ['deposit' => self::plain($paid, $order->get_currency()), 'wallet_reason' => sanitize_text_field($reason), 'wallet_balance' => '']
        );
        return ['ok' => true, 'credited' => wc_format_decimal($base, 2), 'currency' => OMG_Wallet::base()];
    }

    /** Deposit → one gift code, emailed and shown on the order. */
    public static function gift($order_id, $item_id)
    {
        $found = self::find($order_id, $item_id);
        if (is_wp_error($found)) {
            return $found;
        }
        [$order, $item] = $found;
        if ($item->get_meta('_omg_preorder_state') === 'gift_card') {
            return ['ok' => true, 'code' => (string) $item->get_meta('_omg_preorder_gift'), 'already' => true];
        }
        if (self::settled($item)) {
            return new WP_Error('omg_settled', 'This pre-order is already settled.', ['status' => 409]);
        }
        if (!class_exists('OMG_Wallet')) {
            return new WP_Error('omg_no_wallet', 'Gift codes need the OMGGamer Account plugin.', ['status' => 501]);
        }
        [$paid, $base] = self::deposit_amounts($item);
        $codes = OMG_Wallet::create_codes(1, $base, gmdate('Y-m-d 23:59:59', strtotime('+1 year')), sprintf('Pre-order #%s deposit', $order->get_order_number()));
        if (!$codes) {
            return new WP_Error('omg_code_failed', 'Could not create a gift code.', ['status' => 500]);
        }
        $code = OMG_Wallet::pretty($codes[0]);
        self::cancel_balance($item, __('Pre-order deposit turned into a gift code.', 'omggamer-connector'));
        $item->update_meta_data('_omg_preorder_state', 'gift_card');
        $item->update_meta_data('_omg_preorder_gift', $code);
        $item->save();
        $order->add_order_note(sprintf(__('Pre-order deposit %s turned into a gift code.', 'omggamer-connector'), wp_strip_all_tags(wc_price($paid, ['currency' => $order->get_currency()]))));
        if (!$order->has_status('completed')) {
            $order->update_status('completed');
        }
        $emailed = self::mail(
            $order,
            __('Your OMGGamer gift code', 'omggamer-connector'),
            __('Your gift code', 'omggamer-connector'),
            '<p>' . sprintf(esc_html__('Here is a gift code worth your %1$s deposit for %2$s:', 'omggamer-connector'), wp_kses_post(wc_price($paid, ['currency' => $order->get_currency()])), esc_html($item->get_name())) . '</p>'
            . '<p style="font-size:20px;font-weight:700;letter-spacing:1px">' . esc_html($code) . '</p>'
            . '<p>' . esc_html__('Redeem it on your account (Redeem code) or give it to someone. It is valid for one year.', 'omggamer-connector') . '</p>',
            // A guest cannot open an account page: they keep the standard email, which carries the code.
            $order->get_customer_id() ? 'gift' : '',
            ['gift_value' => self::plain($paid, $order->get_currency()), 'gift_expiry' => date_i18n(get_option('date_format'), strtotime('+1 year'))]
        );
        return ['ok' => true, 'code' => $code, 'emailed' => $emailed];
    }

    // ------------------------------------------------------------------ customer account

    /** Pre-order box on the customer's order page (omg_account_order_top, OMGGamer Account 1.2+). */
    public static function account_panel($order)
    {
        if (!$order instanceof WC_Order) {
            return;
        }
        foreach (self::lines($order) as $item_id => $item) {
            $state = (string) $item->get_meta('_omg_preorder_state') ?: 'waiting';
            [$paid] = self::deposit_amounts($item);
            $cur = ['currency' => $order->get_currency()];
            $full = (float) $item->get_meta('_omg_preorder_full') * max(1, (int) $item->get_quantity());
            $left = max(0, $full - (float) $item->get_total());
            echo '<div class="oa-card omg-preorder-box" style="margin-bottom:16px;padding:16px 18px;border:1px solid rgba(124,58,237,.35);border-radius:12px">';
            echo '<strong style="display:block;margin-bottom:6px">' . esc_html(sprintf(__('Pre-order: %s', 'omggamer-connector'), $item->get_name())) . '</strong>';
            $open = !in_array($state, ['balance_paid', 'wallet', 'gift_card'], true);
            if ($state === 'waiting' || $state === 'stock_available') {
                echo '<p>' . sprintf(esc_html__('You paid a %1$s deposit. We will email you when it is back in stock; then you pay the remaining %2$s.', 'omggamer-connector'), wp_kses_post(wc_price($paid, $cur)), wp_kses_post(wc_price($left, $cur))) . '</p>';
            } elseif ($state === 'notified') {
                $b = wc_get_order((int) $item->get_meta('_omg_preorder_balance_order'));
                $due = $b ? (string) $b->get_meta('_omg_preorder_due') : '';
                echo '<p>' . sprintf(esc_html__('It is in stock. Pay the remaining %1$s%2$s to get your key.', 'omggamer-connector'), wp_kses_post(wc_price($b ? $b->get_total() : $left, $cur)), $due ? ' ' . esc_html(sprintf(__('by %s', 'omggamer-connector'), date_i18n(get_option('date_format'), strtotime($due)))) : '') . '</p>';
                if ($b && $b->needs_payment()) {
                    echo '<p><a class="oa-btn oa-btn-primary" href="' . esc_url($b->get_checkout_payment_url()) . '">' . esc_html__('Pay the balance', 'omggamer-connector') . '</a></p>';
                }
            } elseif ($state === 'balance_paid') {
                $b = wc_get_order((int) $item->get_meta('_omg_preorder_balance_order'));
                echo '<p>' . esc_html__('Balance paid. Your key is in the balance order.', 'omggamer-connector') . ($b ? ' <a href="' . esc_url($b->get_view_order_url()) . '">' . esc_html(sprintf(__('Open order #%s', 'omggamer-connector'), $b->get_order_number())) . '</a>' : '') . '</p>';
            } elseif ($state === 'wallet') {
                echo '<p>' . sprintf(esc_html__('Your %s deposit was added to your OMG balance.', 'omggamer-connector'), wp_kses_post(wc_price($paid, $cur))) . '</p>';
            } elseif ($state === 'gift_card') {
                echo '<p>' . esc_html__('Your deposit was turned into this gift code:', 'omggamer-connector') . ' <strong style="letter-spacing:1px">' . esc_html((string) $item->get_meta('_omg_preorder_gift')) . '</strong></p>';
            }
            if ($open) {
                $form = static function ($choice, $label) use ($order, $item_id) {
                    return '<form method="post" style="display:inline-block;margin:4px 8px 0 0">'
                        . wp_nonce_field('omg_preorder_' . $order->get_id(), '_omg_pre', true, false)
                        . '<input type="hidden" name="omg_preorder_choice" value="' . esc_attr($choice) . '">'
                        . '<input type="hidden" name="omg_preorder_order" value="' . esc_attr((string) $order->get_id()) . '">'
                        . '<input type="hidden" name="omg_preorder_item" value="' . esc_attr((string) $item_id) . '">'
                        . '<button type="submit" class="oa-btn" onclick="return confirm(' . esc_attr(wp_json_encode(__('This cancels the pre-order. Continue?', 'omggamer-connector'))) . ')">' . esc_html($label) . '</button></form>';
                };
                echo '<p style="margin:10px 0 0;font-size:13px;opacity:.8">' . esc_html__('Rather not wait?', 'omggamer-connector') . '</p>';
                echo $form('wallet', __('Move deposit to my OMG balance', 'omggamer-connector')); // phpcs:ignore WordPress.Security.EscapeOutput
                echo $form('gift_card', __('Get a gift code instead', 'omggamer-connector')); // phpcs:ignore WordPress.Security.EscapeOutput
            }
            echo '</div>';
        }
    }

    public static function account_post()
    {
        if (empty($_POST['omg_preorder_choice']) || !is_user_logged_in()) {
            return;
        }
        $order_id = (int) ($_POST['omg_preorder_order'] ?? 0);
        $item_id = (int) ($_POST['omg_preorder_item'] ?? 0);
        $choice = sanitize_key(wp_unslash($_POST['omg_preorder_choice']));
        $back = wp_get_referer() ?: wc_get_account_endpoint_url('orders');
        $order = wc_get_order($order_id);
        if (!$order || (int) $order->get_customer_id() !== get_current_user_id()
            || !wp_verify_nonce(sanitize_text_field(wp_unslash($_POST['_omg_pre'] ?? '')), 'omg_preorder_' . $order_id)
            || !in_array($choice, ['wallet', 'gift_card'], true)) {
            wc_add_notice(__('That did not work. Please reload the page and try again.', 'omggamer-connector'), 'error');
            wp_safe_redirect($back);
            exit;
        }
        $lock = OMG_Connector_Auth::lock('order-' . $order_id);
        try {
            $res = $choice === 'wallet'
                ? self::wallet($order_id, $item_id, 'chosen by the customer')
                : self::gift($order_id, $item_id);
        } finally {
            OMG_Connector_Auth::unlock($lock);
        }
        if (is_wp_error($res)) {
            wc_add_notice($res->get_error_message(), 'error');
        } else {
            self::tell_os($order_id, $item_id, $choice);
            wc_add_notice($choice === 'wallet'
                ? __('Done: your deposit is in your OMG balance.', 'omggamer-connector')
                : __('Done: your gift code is shown below and was emailed to you.', 'omggamer-connector'), 'success');
        }
        wp_safe_redirect($back);
        exit;
    }

    /** Tell OMGGamer OS what the customer chose (best effort; OS also reads it from the order). */
    private static function tell_os($order_id, $item_id, $action)
    {
        $code = (string) get_option('omg_connector_storefront', '');
        if ($code === '') {
            return;
        }
        $body = wp_json_encode(['order_id' => (string) $order_id, 'item_id' => (string) $item_id, 'action' => $action]);
        $base = rtrim((string) get_option('omg_connector_os_url', 'https://os.omggamer.com'), '/');
        $ts = (string) time();
        wp_remote_post("{$base}/api/v1/webhooks/storefronts/" . rawurlencode($code) . '/preorders', [
            'timeout' => 10,
            'headers' => [
                'Content-Type' => 'application/json',
                'X-OMG-Timestamp' => $ts,
                'X-OMG-Signature' => hash_hmac('sha256', $ts . '.' . $body, (string) get_option('omg_connector_secret', '')),
            ],
            'body' => $body,
        ]);
    }
}
