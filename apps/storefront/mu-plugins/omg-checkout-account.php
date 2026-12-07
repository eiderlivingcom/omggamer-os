<?php
/**
 * Plugin Name: OMGGamer account at checkout
 * Description: A guest who places an order gets an account at that moment (their order email), so the order and its
 *              keys are in My account straight away. WooCommerce sends the "welcome" email with a link to set a
 *              password. An email that already has an account is not touched: that order stays a guest order until
 *              they sign in and it is theirs to open from the email link.
 * Version: 1.0.0
 */

if (!defined('ABSPATH')) {
    exit;
}

final class OMG_Checkout_Account
{
    public static function init(): void
    {
        add_action('woocommerce_store_api_checkout_order_processed', [__CLASS__, 'create'], 20);
        add_action('woocommerce_checkout_order_processed', static function ($id, $posted, $order): void {
            self::create($order);
        }, 20, 3);
    }

    public static function create($order): void
    {
        if (!$order instanceof WC_Order || $order->get_customer_id() || is_user_logged_in() || !function_exists('wc_create_new_customer')) {
            return;
        }
        $email = sanitize_email((string) $order->get_billing_email());
        if (!is_email($email) || email_exists($email)) {
            return;
        }
        // A blank password makes WooCommerce generate one and send the link to set their own.
        $force = static fn () => 'yes';
        add_filter('pre_option_woocommerce_registration_generate_password', $force);
        try {
            $id = wc_create_new_customer($email, '', '', [
                'first_name' => $order->get_billing_first_name(),
                'last_name' => $order->get_billing_last_name(),
            ]);
        } finally {
            remove_filter('pre_option_woocommerce_registration_generate_password', $force);
        }
        if (is_wp_error($id)) {
            error_log('omg-checkout-account: ' . $id->get_error_message());
            return;
        }
        $order->set_customer_id((int) $id);
        $order->add_order_note('Account created at checkout for ' . $email . '.');
        $order->save();
        foreach (['first_name', 'last_name', 'phone', 'country'] as $f) {
            $v = (string) $order->{"get_billing_$f"}();
            if ($v !== '') {
                update_user_meta($id, "billing_$f", $v);
            }
        }
        update_user_meta($id, 'billing_email', $email);
        if (!headers_sent()) {
            wc_set_customer_auth_cookie((int) $id); // signed in: the thank-you page shows the keys and My account opens
        }
    }
}

OMG_Checkout_Account::init();
