<?php
/**
 * Plugin Name: OMGGamer checkout wallet buttons
 * Description: No "Express Checkout" box at the top of checkout. Amazon Pay and Link are regular payment options in
 *              the list (their express buttons are switched off in the Stripe settings); the Apple Pay / Google Pay
 *              button, which Stripe only offers as a wallet button, sits under the payment options, one per row,
 *              before the terms and "Place order".
 * Version: 1.0.0
 */

if (!defined('ABSPATH')) {
    exit;
}

add_action('wp_head', static function (): void {
    if (!function_exists('is_checkout') || !is_checkout() || is_wc_endpoint_url('order-received')) {
        return;
    }
    ?>
<style id="omg-checkout-wallets">
html body .wc-block-checkout__form{display:flex!important;flex-direction:column!important}
html body .wc-block-checkout__form>*{order:0}
html body .wc-block-checkout__form>div:has(>.wc-block-components-express-payment){order:1;margin:4px 0 20px!important}
html body .wc-block-checkout__form>.wc-block-checkout__order-notes,html body .wc-block-checkout__form>.wc-block-checkout__terms,html body .wc-block-checkout__form>.wc-block-checkout__actions{order:2}
html body .wc-block-components-express-payment--checkout{border:0!important;padding:0!important;margin:0!important;background:transparent!important}
html body .wc-block-components-express-payment--checkout .wc-block-components-express-payment__title-container{display:none!important}
html body .wc-block-components-express-payment-continue-rule{display:none!important}
html body .wc-block-components-express-payment--checkout .wc-block-components-express-payment__content{padding:0!important;border:0!important;background:transparent!important}
html body .wc-block-components-express-payment--checkout .wc-block-components-express-payment__content::before{content:"Or pay with your wallet";display:block;margin:0 0 10px;font-size:13px;color:#9c94b8}
html body .wc-block-components-express-payment--checkout .wc-block-components-express-payment__event-buttons{display:flex!important;flex-direction:column!important;gap:10px!important;grid-template-columns:none!important}
html body .wc-block-components-express-payment--checkout .wc-block-components-express-payment__event-buttons>li{width:100%!important;margin:0!important}
</style>
    <?php
}, 99);
