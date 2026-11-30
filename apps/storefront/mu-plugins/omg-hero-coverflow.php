<?php
/**
 * Plugin Name: OMGGamer home hero carousel (coverflow)
 * Description: The home hero becomes a full-width carousel: the current slide is wide with its title and button,
 *              the slides before and after it show as tall cards on either side, and a click on one brings it to
 *              the middle. It reuses the existing hero slides (and banners from OMGGamer OS) and the existing
 *              slider script (autoplay, arrows, dots, swipe); this only lays the slides out around the active one.
 *              The PRO and first-order cards move into a row under the carousel.
 * Version: 1.0.1
 */

if (!defined('ABSPATH')) {
    exit;
}

add_action('wp_head', static function (): void {
    if (is_admin() || !is_front_page()) {
        return;
    }
    ?>
<style id="omg-hero-coverflow">
html body #omg-hero .omg-wrap{grid-template-columns:minmax(0,1fr)!important;row-gap:16px!important}
html body #omg-hero #omg-hero-side{display:grid!important;grid-template-columns:repeat(2,minmax(0,1fr))!important;gap:16px!important;height:auto!important}
html body #omg-hero #omg-hero-side{align-items:stretch!important}
html body #omg-hero #omg-hero-side>*{min-height:0!important;height:auto!important;padding:22px 26px!important;gap:10px!important;justify-content:center!important}
html body #omg-hero #omg-hero-side>* *{margin-top:0!important}
html body #omg-hero #omg-hero-main{height:auto!important}
html body #omg-hs.omg-cf{display:flex!important;gap:14px;height:460px;min-height:0;background:transparent!important;border-radius:0!important;overflow:hidden;padding:0 0 34px!important;isolation:isolate}
html body #omg-hs.omg-cf .omg-hs-slide{position:relative!important;inset:auto!important;flex:0.55 1 0;min-width:0;height:100%;padding:36px 40px!important;border-radius:22px;overflow:hidden;opacity:1!important;visibility:visible!important;transform:none!important;transition:flex-grow .6s cubic-bezier(.2,.7,.2,1),filter .4s ease!important;cursor:pointer;filter:saturate(.85) brightness(.75)}
html body #omg-hs.omg-cf .omg-hs-slide.is-near{flex-grow:1.6}
html body #omg-hs.omg-cf .omg-hs-slide.is-on{flex-grow:5.2;filter:none;cursor:default}
html body #omg-hs.omg-cf .omg-hs-slide:not(.is-on):hover{filter:saturate(1) brightness(.92)}
html body #omg-hs.omg-cf .omg-hs-art img{object-position:center}
html body #omg-hs.omg-cf .omg-hs-slide:not(.is-on) .omg-hs-copy{opacity:0;transform:translateY(8px);pointer-events:none}
html body #omg-hs.omg-cf .omg-hs-copy{max-width:min(560px,70%)!important;transition:opacity .45s ease .15s,transform .45s ease .15s}
html body #omg-hs.omg-cf .omg-hs-slide.is-on .omg-hs-copy{opacity:1;transform:none}
html body #omg-hs.omg-cf .omg-hs-title{font-size:44px!important;line-height:1.02!important;text-transform:none}
html body #omg-hs.omg-cf .omg-hs-cta{height:50px;padding:0 24px;border-radius:14px;background:linear-gradient(100deg,#7c3aed,#c026d3 55%,#e0115f);color:#fff;font-weight:700;box-shadow:0 10px 28px rgba(124,58,237,.35)}
html body #omg-hs.omg-cf .omg-hs-bar{display:none}
html body #omg-hs.omg-cf .omg-hs-nav{position:absolute;left:0;right:0;top:0;bottom:4px;align-items:flex-end;justify-content:center;z-index:3;pointer-events:none}
html body #omg-hs.omg-cf .omg-hs-nav>*{pointer-events:auto}
html body #omg-hs.omg-cf .omg-hs-dot{background:rgba(255,255,255,.28)}
html body #omg-hs.omg-cf .omg-hs-dot.is-on{background:linear-gradient(90deg,#8b5cf6,#ff2d8a)}
html body #omg-hs.omg-cf .omg-hs-arr{position:absolute;top:calc(50% - 38px);width:44px;height:44px;background:rgba(13,6,25,.7)}
html body #omg-hs.omg-cf .omg-hs-arr.prev{left:10px}
html body #omg-hs.omg-cf .omg-hs-arr.next{right:10px}
@media (max-width:1100px){html body #omg-hs.omg-cf{height:420px}html body #omg-hs.omg-cf .omg-hs-title{font-size:34px!important}html body #omg-hs.omg-cf .omg-hs-slide.is-far{flex-grow:.35}}
@media (max-width:767px){
html body #omg-hero #omg-hero-side{grid-template-columns:minmax(0,1fr)!important}
html body #omg-hs.omg-cf{height:440px;gap:8px}
html body #omg-hs.omg-cf .omg-hs-slide{padding:22px 20px!important;border-radius:18px}
html body #omg-hs.omg-cf .omg-hs-slide.is-on{flex-grow:12}
html body #omg-hs.omg-cf .omg-hs-slide.is-near{flex-grow:1}
html body #omg-hs.omg-cf .omg-hs-slide.is-far{display:none!important}
html body #omg-hs.omg-cf .omg-hs-copy{max-width:100%!important}
html body #omg-hs.omg-cf .omg-hs-title{font-size:28px!important}
html body #omg-hs.omg-cf .omg-hs-cta{white-space:nowrap;height:46px;padding:0 18px;font-size:14px}
html body #omg-hs.omg-cf .omg-hs-slide.is-near{flex-grow:.7}
html body #omg-hs.omg-cf .omg-hs-arr{display:none}
}
@media (prefers-reduced-motion:reduce){html body #omg-hs.omg-cf .omg-hs-slide,html body #omg-hs.omg-cf .omg-hs-copy{transition:none!important}}
</style>
    <?php
}, 99);

add_action('wp_footer', static function (): void {
    if (is_admin() || !is_front_page()) {
        return;
    }
    ?>
<script id="omg-hero-coverflow-js">
(function(){
  function init(){
    var root = document.getElementById('omg-hs'); if (!root || root.classList.contains('omg-cf')) return;
    var slides = [].slice.call(root.querySelectorAll('.omg-hs-slide')); if (slides.length < 2) return;
    var dots = [].slice.call(root.querySelectorAll('.omg-hs-dot')), n = slides.length;
    root.classList.add('omg-cf');
    function layout(){
      var cur = slides.findIndex(function(s){ return s.classList.contains('is-on'); }); if (cur < 0) cur = 0;
      slides.forEach(function(s, k){
        var rel = (k - cur + n) % n; if (rel > n / 2) rel -= n;
        s.style.order = String(rel + n);
        s.classList.toggle('is-near', Math.abs(rel) === 1);
        s.classList.toggle('is-far', Math.abs(rel) > 1);
      });
    }
    layout();
    new MutationObserver(layout).observe(root, {subtree: true, attributes: true, attributeFilter: ['class']});
    // A side card is brought to the middle instead of being followed.
    slides.forEach(function(s, k){
      s.addEventListener('click', function(e){
        if (s.classList.contains('is-on')) return;
        e.preventDefault();
        if (dots[k]) { dots[k].click(); }
      });
    });
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init); else init();
})();
</script>
    <?php
}, 95);
