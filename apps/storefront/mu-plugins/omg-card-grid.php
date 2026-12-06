<?php
/**
 * Plugin Name: OMGGamer product card grid
 * Description: Keeps home product cards the same width and cover height in every row: equal grid columns, a cover
 *              that never shrinks to fit a long title, and a body that takes the leftover height.
 * Version: 1.0.0
 */

if (!defined('ABSPATH')) {
    exit;
}

add_action('wp_head', static function (): void {
    echo '<style id="omg-card-grid">'
        . 'html body .omg-grid6.brxe-block{display:grid!important;grid-template-columns:repeat(6,minmax(0,1fr))!important;align-items:stretch}'
        . '@media(max-width:991px){html body .omg-grid6.brxe-block{grid-template-columns:repeat(3,minmax(0,1fr))!important}}'
        . '@media(max-width:767px){html body .omg-grid6.brxe-block{grid-template-columns:repeat(2,minmax(0,1fr))!important}}'
        . 'html body .omg-grid6>.omg-ac{min-width:0;width:auto}'
        . 'html body .omg-ac-card{min-width:0}'
        . 'html body .omg-ac-cover{flex:0 0 auto}'
        . 'html body .omg-ac-body{flex:1 0 auto;min-width:0}'
        . 'html body .omg-ac-title{overflow-wrap:anywhere}'
        . '</style>';
}, 99);
