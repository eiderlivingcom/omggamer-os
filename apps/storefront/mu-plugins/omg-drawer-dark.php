<?php
/**
 * Plugin Name: OMGGamer cart drawer, dark theme fixes
 * Description: "Complete your order" cards in the cart drawer: product names and small print readable on the dark
 *              theme (they used the light theme's ink colour).
 * Version: 1.0.0
 */

if (!defined('ABSPATH')) {
    exit;
}

add_action('wp_head', static function (): void {
    if (is_admin()) {
        return;
    }
    echo '<style id="omg-drawer-dark">'
        . 'html body .omgd-recs .nm{color:#e9e5f7!important}'
        . 'html body .omgd-recs .nm:hover{color:#d8b4fe!important}'
        . 'html body .omgd-recs .ft b{color:#fff!important}'
        . 'html body .omgd-recs .ft small{color:#9c94b8!important}'
        . 'html body .omgd-recs h3{color:#f2f0fa!important}'
        . '</style>';
}, 99);
