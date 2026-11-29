<?php
/**
 * Plugin Name: OMGGamer PRO line in cart and checkout
 * Description: The PRO membership is chosen and explained in the "Choose your PRO benefit" box, and charged on
 *              its own "PRO" totals line, with the monthly renewal under "Monthly recurring total". So its product
 *              row (image, description, trial and sign-up text, quantity) is not repeated in the cart and checkout
 *              item lists. Nothing about how PRO is charged changes.
 * Version: 1.0.0
 */

if (!defined('ABSPATH')) {
    exit;
}

add_action('wp_footer', static function (): void {
    if (!function_exists('is_cart') || !(is_cart() || is_checkout()) || (function_exists('is_wc_endpoint_url') && is_wc_endpoint_url('order-received'))) {
        return;
    }
    $id = class_exists('OMG_Pro_Offer') ? (int) OMG_Pro_Offer::PRODUCT : 1906;
    $name = trim(wp_strip_all_tags((string) get_the_title($id)));
    if ($name === '') {
        return;
    }
    ?>
<script id="omg-pro-row-js">
(function(){
  var name = <?php echo wp_json_encode($name); ?>;
  var rows = '.wc-block-cart-items__row, .wc-block-components-order-summary-item, .woocommerce-cart-form__cart-item, .cart_item';
  function hide(){
    document.querySelectorAll(rows).forEach(function(r){
      if (r.getAttribute('data-omg-pro') !== null) return;
      var n = r.querySelector('.wc-block-components-product-name, .product-name, .wc-block-components-order-summary-item__description');
      if (n && n.textContent.trim().indexOf(name) === 0) { r.setAttribute('data-omg-pro', ''); r.style.display = 'none'; }
    });
  }
  function start(){ hide(); if (window.MutationObserver) new MutationObserver(hide).observe(document.body, {childList: true, subtree: true}); }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start); else start();
})();
</script>
    <?php
}, 90);
