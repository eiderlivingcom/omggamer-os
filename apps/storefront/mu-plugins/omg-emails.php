<?php
/**
 * Plugin Name: OMGGamer emails
 * Description: The store's transactional emails in the OMGGamer design (templates built by apps/storefront/emails).
 *              Order, pre-order and PRO emails are sent from order@omggamer.email, account emails from
 *              support@omggamer.email; replies go to support. License keys are never put in an email.
 *              If a design cannot be filled completely, the standard email is sent instead.
 *              Switch off: wp option update omg_emails_off 1
 * Version: 1.0.1
 */

if (!defined('ABSPATH')) {
    exit;
}

final class OMG_Emails
{
    private const ORDERS = 'order@omggamer.email';
    private const SUPPORT = 'support@omggamer.email';
    private const EMPTY = '__EMPTY__';
    private const ORDER_IDS = ['customer_processing_order', 'customer_on_hold_order', 'customer_completed_order', 'customer_failed_order', 'customer_refunded_order', 'customer_partially_refunded_order'];

    /** Sender of the message being sent right now ('' = the default, order@). */
    private static $from = '';
    private static $meta = null;

    public static function init(): void
    {
        add_filter('wp_mail_from', static fn () => self::$from ?: self::ORDERS, 9999);
        add_filter('wp_mail_from_name', static fn () => 'OMGGamer', 9999);
        if (get_option('omg_emails_off')) {
            return;
        }
        add_filter('woocommerce_mail_callback_params', [__CLASS__, 'woo'], 99, 2);
        add_action('woocommerce_email_sent', static function () { self::$from = ''; }, 1);
        add_action('wp_mail_succeeded', static function () { self::$from = ''; });
        add_action('wp_mail_failed', static function () { self::$from = ''; });
        add_filter('password_change_email', [__CLASS__, 'password_changed'], 99, 2);
        add_action('woocommerce_order_status_cancelled', [__CLASS__, 'cancelled'], 20, 2);
        add_action('woocommerce_subscription_status_pending-cancel', [__CLASS__, 'pro_cancelled']);
        add_filter('omg_preorder_email', [__CLASS__, 'preorder'], 10, 4);
    }

    /* ------------------------------------------------------------ rendering */

    private static function meta(): array
    {
        if (self::$meta === null) {
            $json = json_decode((string) @file_get_contents(__DIR__ . '/omg-emails/meta.json'), true);
            self::$meta = is_array($json) ? $json : [];
        }
        return self::$meta;
    }

    private static function row(string $k, string $v, bool $strong = false): string
    {
        $tpl = (string) (self::meta()[$strong ? 'total_row' : 'row'] ?? '');
        // The row template is a one-row table; only the <tr> is needed.
        preg_match('#<tr>.*</tr>#s', $tpl, $m);
        return strtr($m[0] ?? '', ['__K__' => $k, '__V__' => $v]);
    }

    /**
     * Fill one design. $vars are plain text unless listed in $html. $items: lines of the order, $totals: rows.
     * Returns [subject, html] or null when anything the design needs is missing.
     */
    public static function render(string $id, array $vars, array $items = [], array $totals = []): ?array
    {
        $doc = (string) @file_get_contents(__DIR__ . "/omg-emails/$id.html");
        $m = self::meta()['mails'][$id] ?? null;
        if ($doc === '' || !$m) {
            return null;
        }
        $vars += ['logo_url' => content_url('uploads/omg-brand/email-logo.png'), 'year' => gmdate('Y'), 'customer_name' => 'there'];
        if (empty($vars['set_password_url'])) {
            $doc = preg_replace('#<!--setpw-->.*?<!--/setpw-->#s', '', $doc);
        }
        if (preg_match('#<!-- item: repeat for every product -->(.*?)<!-- /item -->#s', $doc, $it)) {
            $lines = '';
            foreach ($items as $item) {
                $one = $it[1];
                if (empty($item['item_image'])) {
                    $one = preg_replace('#<img src="\{\{item_image\}\}"[^>]*>#', '', $one);
                }
                foreach (['item_platform', 'item_region', 'item_type'] as $chip) {
                    if (empty($item[$chip])) {
                        $one = preg_replace('#<span style="[^"]*">\{\{' . $chip . '\}\}</span>#', '', $one);
                    }
                }
                $lines .= preg_replace_callback('/\{\{(item_\w+)\}\}/', static fn ($x) => esc_html((string) ($item[$x[1]] ?? '')), $one);
            }
            if ($lines === '') {
                return null;
            }
            $doc = str_replace($it[0], $lines, $doc);
        }
        if (strpos($doc, '<!--totals-->') !== false) {
            if (!$totals) {
                return null;
            }
            $trs = '';
            foreach ($totals as $n => $t) {
                $trs .= self::row(esc_html($t[0]), esc_html($t[1]), $n === count($totals) - 1);
            }
            $doc = preg_replace('#<!--totals-->.*?<!--/totals-->#s', str_replace('$', '\$', '<table role="presentation" width="100%" cellpadding="0" cellspacing="0">' . $trs . '</table>'), $doc);
        }
        $fill = static function (string $text, bool $escape) use ($vars): string {
            return preg_replace_callback('/\{\{(\w+)\}\}/', static function ($x) use ($vars, $escape) {
                $v = (string) ($vars[$x[1]] ?? '');
                if ($v === '') {
                    return self::EMPTY;
                }
                if (!$escape) {
                    return $v;
                }
                return preg_match('/_url$/', $x[1]) ? esc_url($v) : esc_html($v);
            }, $text);
        };
        $doc = $fill($doc, true);
        $subject = $fill((string) $m['subject'], false);
        // Facts nobody has (for example a refund reference) drop their row.
        $doc = preg_replace('#<tr><td style="[^"]*">[^<]*</td><td align="right" style="[^"]*">(?:&minus;)?' . self::EMPTY . '</td></tr>#', '', $doc);
        if (strpos($doc . $subject, self::EMPTY) !== false) {
            return null;
        }
        return [$subject, $doc];
    }

    private static function send(string $to, string $id, array $vars, array $items = [], array $totals = []): bool
    {
        $r = self::render($id, $vars, $items, $totals);
        if (!$r || !is_email($to)) {
            return false;
        }
        self::$from = (self::meta()['mails'][$id]['from'] ?? '') === 'support' ? self::SUPPORT : self::ORDERS;
        $ok = wp_mail($to, $r[0], $r[1], ['Content-Type: text/html; charset=UTF-8', 'Reply-To: OMGGamer Support <' . self::SUPPORT . '>']);
        self::$from = '';
        return $ok;
    }

    /* ------------------------------------------------------------ order data */

    private static function money($amount, string $currency): string
    {
        return trim(html_entity_decode(wp_strip_all_tags(wc_price((float) $amount, ['currency' => $currency])), ENT_QUOTES, 'UTF-8'));
    }

    private static function when($ts = null): string
    {
        return wp_date('j F Y, H:i', $ts ?: time());
    }

    private static function fact(WC_Product $p, string $key): string
    {
        $id = $p->get_parent_id() ?: $p->get_id();
        $v = trim((string) get_post_meta($id, '_omg_listing_' . $key, true));
        if ($v === '') {
            $v = trim((string) $p->get_attribute('pa_' . $key)) ?: trim((string) $p->get_attribute($key));
        }
        if ($v === '' && $p->get_parent_id()) {
            $parent = wc_get_product($p->get_parent_id());
            $v = $parent ? trim((string) $parent->get_attribute('pa_' . $key)) : '';
        }
        return strpos($v, ',') === false ? html_entity_decode($v, ENT_QUOTES) : '';
    }

    private static function items(WC_Order $order): array
    {
        $out = [];
        foreach ($order->get_items() as $item) {
            $p = $item->get_product();
            $img = $p && $p->get_image_id() ? (string) wp_get_attachment_image_url($p->get_image_id(), 'thumbnail') : '';
            $type = $p ? self::fact($p, 'type') : '';
            $out[] = [
                'item_name' => html_entity_decode(wp_strip_all_tags($item->get_name()), ENT_QUOTES),
                'item_qty' => (string) $item->get_quantity(),
                'item_total' => self::money($order->get_line_subtotal($item, true), $order->get_currency()),
                'item_image' => $img,
                'item_platform' => $p ? self::fact($p, 'platform') : '',
                'item_region' => $p ? self::fact($p, 'region') : '',
                'item_type' => strcasecmp($type, 'Key') === 0 ? 'Digital key' : $type,
            ];
        }
        return $out;
    }

    /** The order's own total lines (discounts, fees, wallet, tax...), with the total last. */
    private static function totals(WC_Order $order): array
    {
        $rows = [];
        $total = null;
        foreach ($order->get_order_item_totals() as $key => $t) {
            $label = rtrim(trim(html_entity_decode(wp_strip_all_tags((string) $t['label']), ENT_QUOTES, 'UTF-8')), ':');
            $value = trim(preg_replace('/\s+/', ' ', html_entity_decode(wp_strip_all_tags((string) $t['value']), ENT_QUOTES, 'UTF-8')));
            if ($key === 'payment_method' || $value === '') {
                continue;
            }
            if ($key === 'order_total') {
                $total = [$label, $value];
            } else {
                $rows[] = [$label, $value];
            }
        }
        $rows[] = $total ?: ['Total', self::money($order->get_total(), $order->get_currency())];
        return $rows;
    }

    private static function physical(WC_Order $order): bool
    {
        foreach ($order->get_items() as $item) {
            $p = $item->get_product();
            if ($p && $p->needs_shipping()) {
                return true;
            }
        }
        return false;
    }

    private static function base(WC_Order $order): array
    {
        $items = self::items($order);
        $first = $items[0] ?? [];
        $products = $order->get_items();
        $line = $products ? reset($products) : null;
        $total = self::money($order->get_total(), $order->get_currency());
        return [
            [
                'customer_name' => $order->get_billing_first_name() ?: 'there',
                'order_number' => (string) $order->get_order_number(),
                'order_date' => $order->get_date_created() ? self::when($order->get_date_created()->getTimestamp()) : '',
                'payment_method' => (string) $order->get_payment_method_title(),
                'billing_email' => (string) $order->get_billing_email(),
                'total' => $total,
                'event_date' => self::when(),
                'item_platform' => ($first['item_platform'] ?? '') ?: 'its platform',
                'item_region' => ($first['item_region'] ?? '') ?: 'the product region',
                'activation_guide_url' => $line && $line->get_product_id() ? get_permalink($line->get_product_id()) . '#omg-dg-tabs' : home_url('/account/keys/'),
            ],
            $items,
        ];
    }

    private static function preorder_line(WC_Order $order)
    {
        foreach ($order->get_items() as $item) {
            if ((float) $item->get_meta('_omg_preorder_full') > 0) {
                return $item;
            }
        }
        return null;
    }

    /* ------------------------------------------------------------ WooCommerce emails */

    public static function woo(array $params, $email): array
    {
        self::$from = '';
        try {
            $built = $email instanceof WC_Email ? self::for_woo($email) : null;
            if ($built) {
                [$id, $vars, $items, $totals] = $built;
                $r = self::render($id, $vars, $items, $totals);
                if ($r) {
                    self::$from = (self::meta()['mails'][$id]['from'] ?? '') === 'support' ? self::SUPPORT : self::ORDERS;
                    $headers = array_filter(preg_split('/\r\n|\n/', is_array($params[3]) ? implode("\n", $params[3]) : (string) $params[3]), static fn ($h) => $h !== '' && !preg_match('/^(content-type|reply-to):/i', $h));
                    $headers[] = 'Content-Type: text/html; charset=UTF-8';
                    $headers[] = 'Reply-To: OMGGamer Support <' . self::SUPPORT . '>';
                    $params[1] = $r[0];
                    $params[2] = self::order_markup($r[1], $email);
                    $params[3] = implode("\r\n", $headers) . "\r\n";
                }
            }
        } catch (Throwable $e) {
            error_log('omg-emails: ' . $e->getMessage()); // the standard email goes out unchanged
            self::$from = '';
        }
        return $params;
    }

    /**
     * schema.org Order markup: Gmail shows an order card (number, items, View order button) above the message
     * once the sender is registered with Google's email markup programme. Other clients ignore it.
     */
    private static function order_markup(string $html, $email): string
    {
        $order = $email->object ?? null;
        if (!$order instanceof WC_Order || !in_array((string) $email->id, ['customer_processing_order', 'customer_completed_order', 'customer_on_hold_order'], true)) {
            return $html;
        }
        $view = $order->get_view_order_url();
        $offers = [];
        foreach ($order->get_items() as $item) {
            $product = $item->get_product();
            $offers[] = [
                '@type' => 'Offer',
                'itemOffered' => array_filter([
                    '@type' => 'Product',
                    'name' => $item->get_name(),
                    'sku' => $product ? $product->get_sku() : '',
                    'url' => $product ? get_permalink($product->get_id()) : '',
                    'image' => $product ? wp_get_attachment_image_url($product->get_image_id(), 'medium') : '',
                ]),
                'price' => (string) wc_format_decimal($item->get_total(), 2),
                'priceCurrency' => $order->get_currency(),
                'eligibleQuantity' => ['@type' => 'QuantitativeValue', 'value' => (int) $item->get_quantity()],
            ];
        }
        $data = [
            '@context' => 'http://schema.org',
            '@type' => 'Order',
            'merchant' => ['@type' => 'Organization', 'name' => 'OMGGamer'],
            'orderNumber' => (string) $order->get_order_number(),
            'orderDate' => $order->get_date_created() ? $order->get_date_created()->format('c') : '',
            'orderStatus' => $email->id === 'customer_completed_order' ? 'http://schema.org/OrderDelivered' : 'http://schema.org/OrderProcessing',
            'priceCurrency' => $order->get_currency(),
            'price' => (string) wc_format_decimal($order->get_total(), 2),
            'acceptedOffer' => $offers,
            'url' => $view,
            'potentialAction' => ['@type' => 'ViewAction', 'url' => $view, 'target' => $view],
        ];
        $json = '<script type="application/ld+json">' . wp_json_encode(array_filter($data), JSON_UNESCAPED_SLASHES | JSON_UNESCAPED_UNICODE) . '</script>';
        return stripos($html, '</head>') !== false ? preg_replace('#</head>#i', $json . '</head>', $html, 1) : $html . $json;
    }

    private static function for_woo(WC_Email $email): ?array
    {
        $id = (string) $email->id;
        $account = ['customer_new_account', 'customer_reset_password', 'customer_verify_email'];
        if (in_array($id, $account, true)) {
            $user = $email->object instanceof WP_User ? $email->object : get_user_by('login', (string) ($email->user_login ?? ''));
            $address = $user ? $user->user_email : (string) ($email->user_email ?? '');
            $vars = [
                'customer_name' => ($user ? ($user->first_name ?: $user->display_name) : '') ?: 'there',
                'account_email' => $address,
                'event_date' => self::when(),
            ];
            if ($id === 'customer_new_account') {
                // A customer whose password was generated needs the link to set one.
                if (!empty($email->password_generated) && empty($email->set_password_url)) {
                    return null;
                }
                $vars['set_password_url'] = !empty($email->password_generated) ? (string) $email->set_password_url : '';
                return ['welcome', $vars, [], []];
            }
            if ($id === 'customer_verify_email') {
                $vars['verify_url'] = (string) ($email->verify_url ?? '');
                $vars['expiry_time'] = '24 hours';
                return ['verify-email', $vars, [], []];
            }
            if (empty($email->reset_key) || !$user) {
                return null;
            }
            $vars['reset_url'] = add_query_arg(['key' => $email->reset_key, 'id' => $user->ID], wc_get_endpoint_url('lost-password', '', wc_get_page_permalink('myaccount')));
            $hours = (int) round((int) apply_filters('password_reset_expiration', DAY_IN_SECONDS) / HOUR_IN_SECONDS);
            $vars['expiry_time'] = $hours . ' hours';
            return ['reset-password', $vars, [], []];
        }

        $order = $email->object ?? null;
        $renewal = ['customer_processing_renewal_order', 'customer_completed_renewal_order', 'customer_renewal_invoice'];
        if (!$order instanceof WC_Order || (!in_array($id, self::ORDER_IDS, true) && !in_array($id, $renewal, true)) || self::physical($order)) {
            return null;
        }
        [$vars, $items] = self::base($order);
        $totals = self::totals($order);

        if (in_array($id, $renewal, true)) {
            $vars['pro_price_recurring'] = $vars['total'];
            if ($id === 'customer_renewal_invoice') {
                return $order->has_status('failed') ? ['pro-payment-failed', $vars, [], []] : null;
            }
            $vars['invoice_number'] = $vars['order_number'];
            return ['pro-renewal', $vars, [], []];
        }
        if ($id === 'customer_refunded_order' || $id === 'customer_partially_refunded_order') {
            $partial = !empty($email->partial_refund);
            $refund = $email->refund ?? null;
            $refunds = $order->get_refunds();
            if (!$refund instanceof WC_Order_Refund) {
                $refund = $refunds ? reset($refunds) : null;
            }
            $amount = $partial && $refund ? $refund->get_amount() : $order->get_total_refunded();
            if ((float) $amount <= 0) {
                return null;
            }
            $vars['refund_amount'] = self::money($amount, $order->get_currency());
            $vars['refund_type'] = $partial ? 'Partial refund' : 'Full refund';
            $vars['refund_method'] = (string) $order->get_payment_method_title();
            $vars['refund_reference'] = $refund ? 'RF-' . $refund->get_id() : '';
            $vars['refund_reason'] = $refund ? (string) $refund->get_reason() : '';
            return ['refund', $vars, $items, $totals];
        }
        $pre = self::preorder_line($order);
        if ($pre && in_array($id, ['customer_processing_order', 'customer_on_hold_order'], true) && $order->is_paid()) {
            $qty = max(1, (int) $pre->get_quantity());
            $full = (float) $pre->get_meta('_omg_preorder_full') * $qty;
            $paid = (float) $pre->get_total() + (float) $pre->get_total_tax();
            $vars['full_price'] = self::money($full, $order->get_currency());
            $vars['deposit'] = self::money($paid, $order->get_currency());
            $vars['balance'] = self::money(max(0, $full - $paid), $order->get_currency());
            return ['preorder-confirmed', $vars, $items, []];
        }
        if ($id === 'customer_processing_order') {
            return ['order-confirmation', $vars, $items, $totals];
        }
        if ($id === 'customer_on_hold_order') {
            return ['order-review', $vars, $items, $totals];
        }
        if ($id === 'customer_completed_order') {
            return ['order-completed', $vars, $items, $totals];
        }
        if ($id === 'customer_failed_order') {
            $vars['failure_reason'] = '';
            $vars['retry_url'] = $order->get_checkout_payment_url();
            return ['payment-failed', $vars, $items, []];
        }
        return null;
    }

    /* ------------------------------------------------------------ events WooCommerce has no customer email for */

    public static function cancelled($order_id, $order = null): void
    {
        $order = $order instanceof WC_Order ? $order : wc_get_order($order_id);
        if (!$order || self::physical($order) || $order->get_meta('_omg_cancel_emailed') || $order->get_meta('_omg_preorder_balance_for')) {
            return;
        }
        [$vars, $items] = self::base($order);
        $vars['cancel_reason'] = '';
        $vars['money_status'] = $order->get_date_paid() ? 'Our team handles any payment already taken' : 'No payment was completed';
        if (self::send((string) $order->get_billing_email(), 'order-cancelled', $vars, $items, [])) {
            $order->update_meta_data('_omg_cancel_emailed', 1);
            $order->save();
        }
    }

    public static function pro_cancelled($subscription): void
    {
        if (!is_object($subscription) || !method_exists($subscription, 'get_billing_email')) {
            return;
        }
        $end = method_exists($subscription, 'get_time') ? (int) ($subscription->get_time('end') ?: $subscription->get_time('next_payment')) : 0;
        self::send((string) $subscription->get_billing_email(), 'pro-cancelled', [
            'customer_name' => $subscription->get_billing_first_name() ?: 'there',
            'event_date' => self::when(),
            'pro_end_date' => $end ? wp_date('j F Y', $end) : '',
        ]);
    }

    public static function password_changed(array $mail, array $user): array
    {
        $r = self::render('password-changed', [
            'customer_name' => ($user['first_name'] ?? '') ?: (($user['display_name'] ?? '') ?: 'there'),
            'event_date' => self::when(),
            'reset_url' => wp_lostpassword_url(),
        ]);
        if ($r) {
            self::$from = self::SUPPORT;
            $mail['subject'] = $r[0];
            $mail['message'] = $r[1];
            $mail['headers'] = ['Content-Type: text/html; charset=UTF-8', 'Reply-To: OMGGamer Support <' . self::SUPPORT . '>'];
        }
        return $mail;
    }

    /** Pre-order emails of the catalogue connector: $kind is ready | wallet | gift. */
    public static function preorder($sent, $order, $kind, $data): bool
    {
        if ($sent || !$order instanceof WC_Order || !is_array($data)) {
            return (bool) $sent;
        }
        try {
            [$vars, $items] = self::base($order);
            $id = ['ready' => 'preorder-ready', 'wallet' => 'preorder-wallet', 'gift' => 'gift-code'][$kind] ?? '';
            return $id !== '' && self::send((string) $order->get_billing_email(), $id, $data + $vars, $items, []);
        } catch (Throwable $e) {
            error_log('omg-emails: ' . $e->getMessage());
            return false;
        }
    }
}

OMG_Emails::init();
