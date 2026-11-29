<?php
/**
 * Plugin Name: OMGGamer product facts icons
 * Description: The Platform / Type / Delivery facts on product pages get meaningful icons instead of the same grey
 *              symbols: the platform's own logo (the .omg-pf badges from "OMGGamer platform icons": PlayStation,
 *              Xbox, Steam, Nintendo, Epic…), an icon for the product type (key, account, gift card, top-up,
 *              subscription) and a yellow bolt when delivery is instant. Genre chips follow the dark theme; empty chips are hidden.
 * Version: 1.0.5
 */

if (!defined('ABSPATH')) {
    exit;
}

add_action('wp_footer', static function (): void {
    if (!function_exists('is_product') || !is_product()) {
        return;
    }
    $svg = static function (string $body, string $stroke = '#c4b5fd', string $fill = 'none'): string {
        $s = "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='{$fill}' stroke='{$stroke}' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'>{$body}</svg>";
        return 'url("data:image/svg+xml,' . rawurlencode($s) . '")';
    };
    $icons = [
        'key' => $svg("<rect x='2' y='6' width='20' height='12' rx='3'/><path d='M7 10.5v3M9.5 10.5v3M12 10.5v3M15.5 12h3'/>"),
        'account' => $svg("<circle cx='12' cy='8' r='4'/><path d='M4 21a8 8 0 0 1 16 0'/>"),
        'gift' => $svg("<rect x='3' y='8' width='18' height='4' rx='1'/><path d='M12 8v13M19 12v9H5v-9M7.5 8a2.5 2.5 0 0 1 0-5C11 3 12 8 12 8s1-5 4.5-5a2.5 2.5 0 0 1 0 5'/>"),
        'topup' => $svg("<circle cx='9' cy='9' r='6'/><path d='M15.1 9.3A6 6 0 1 1 9.3 15.1M9 6.5v5M7 8h3a1 1 0 0 1 0 2H8a1 1 0 0 0 0 2h3'/>"),
        'region' => $svg("<circle cx='12' cy='12' r='9'/><path d='M3 12h18M12 3a14 14 0 0 1 0 18M12 3a14 14 0 0 0 0 18'/>"),
        'genre' => $svg("<path d='M20.6 13.4 13.4 20.6a2 2 0 0 1-2.8 0L3 13V3h10l7.6 7.6a2 2 0 0 1 0 2.8z'/><circle cx='7.5' cy='7.5' r='1.5'/>"),
        'subscription' => $svg("<path d='M21 12a9 9 0 1 1-3-6.7L21 8M21 3v5h-5'/>"),
        'developer' => $svg("<path d='m8 8-4 4 4 4M16 8l4 4-4 4M13.5 5l-3 14'/>"),
        'publisher' => $svg("<path d='M4 21V7l8-4 8 4v14M4 21h16M9 21v-5h6v5M9 10h.01M15 10h.01'/>"),
        'release' => $svg("<rect x='3' y='5' width='18' height='16' rx='2'/><path d='M3 10h18M8 3v4M16 3v4'/>"),
        'age' => $svg("<path d='M12 3 4 6v6c0 5 3.5 8 8 9 4.5-1 8-4 8-9V6z'/><path d='m9 12 2 2 4-4'/>"),
        'bolt' => $svg("<path d='M13 2 4 14h7l-1 8 9-12h-7z'/>", '#f5c84c', '#f5c84c'),
        'clock' => $svg("<circle cx='12' cy='12' r='9'/><path d='M12 7v5l3 2'/>", '#c4b5fd'),
    ];
    ?>
<style id="omg-spec-icons">
html body #omg-dg .omg-dg-spec::before{background-color:#241a3d!important;width:34px!important;height:34px!important;min-width:34px!important;border-radius:10px!important;background-size:17px!important;background-position:center!important;background-repeat:no-repeat!important}
html body #omg-dg .omg-dg-chip{background:#211a36!important;border:1px solid #3b3256!important;color:#d8d2ee!important}
html body #omg-dg .omg-dg-chip span{color:#d8d2ee!important}
html body #omg-dg .omg-dg-chip[data-empty]{display:none!important}
html body #omg-dg .omg-dg-spec[data-ic]::before{background-color:#241a3d!important;background-image:var(--omg-ic)!important;background-size:17px!important}
html body #omg-dg .omg-dg-spec[data-ic="bolt"]::before{background-color:rgba(245,200,76,.16)!important;box-shadow:inset 0 0 0 1px rgba(245,200,76,.35)}
<?php foreach ($icons as $k => $u) : ?>html body #omg-dg .omg-dg-spec[data-ic="<?php echo esc_attr($k); ?>"]{--omg-ic:<?php echo $u; // phpcs:ignore -- encoded above ?>}
<?php endforeach; ?>
html body #omg-dg .omg-dg-spec.has-pf::before{display:none!important}
html body #omg-dg .omg-dg-spec:not([data-ic]):not(.has-pf)::before{background-image:none!important}
html body #omg-dg #omg-dg-specs .omg-dg-spec{grid-template-columns:34px auto minmax(0,1fr)!important;column-gap:16px!important}
html body #omg-dg #omg-dg-specs .omg-dg-spec .omg-spec-pf{position:static!important;grid-column:1;grid-row:1/span 2;align-self:center;width:34px!important;height:34px!important;min-width:34px!important;border-radius:10px!important;border:0!important;box-shadow:none!important;transform:none!important;margin:0!important}
html body #omg-dg #omg-dg-specs .omg-dg-spec .omg-spec-pf::before{width:17px!important;height:17px!important}
html body #omg-dg .omg-dg-spec .omg-spec-pf[data-pf="steam"],html body #omg-dg .omg-dg-spec .omg-spec-pf[data-pf="epic-games"],html body #omg-dg .omg-dg-spec .omg-spec-pf[data-pf="rockstar-games"]{background-size:19px!important;background-position:center!important;background-repeat:no-repeat!important}
</style>
<script id="omg-spec-icons-js">
(function(){
  function run(){
    var pf = document.getElementById('omg-dg-spec-platform');
    if (pf && !pf.classList.contains('has-pf')) {
      var a = pf.querySelector('a[href*="/platform/"]');
      var m = a && a.getAttribute('href').match(/\/platform\/([^\/?#]+)/);
      if (m) {
        var s = document.createElement('span'); s.className = 'omg-pf omg-spec-pf'; s.setAttribute('data-pf', m[1]); s.setAttribute('aria-hidden', 'true');
        pf.insertBefore(s, pf.firstChild); pf.classList.add('has-pf');
      }
    }
    var ty = document.getElementById('omg-dg-spec-type');
    if (ty) {
      var t = (ty.querySelector('.omg-dg-spec-v') || ty).textContent.toLowerCase();
      ty.setAttribute('data-ic', /gift/.test(t) ? 'gift' : /account/.test(t) ? 'account' : /top.?up|currency|points|coins|credit|v-?bucks|gems|gold/.test(t) ? 'topup' : /subscription|membership/.test(t) ? 'subscription' : 'key');
    }
    ['region', 'genre', 'developer', 'publisher', 'release', 'age'].forEach(function(k){ var el = document.getElementById('omg-dg-spec-' + k); if (el && !el.hasAttribute('data-ic')) el.setAttribute('data-ic', k); });
    document.querySelectorAll('#omg-dg .omg-dg-chip').forEach(function(c){ if (!c.textContent.trim()) c.setAttribute('data-empty', ''); });
    var dl = document.getElementById('omg-dg-spec-delivery');
    if (dl && !dl.hasAttribute('data-ic')) {
      dl.setAttribute('data-ic', /instant/i.test((dl.querySelector('.omg-dg-spec-v') || dl).textContent) ? 'bolt' : 'clock');
    }
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', run); else run();
  // The page's own script fills some facts in later (e.g. the product type): follow those changes.
  window.addEventListener('load', run);
  var specs = document.getElementById('omg-dg-specs');
  if (specs && window.MutationObserver) { var busy = false; new MutationObserver(function(){ if (busy) return; busy = true; requestAnimationFrame(function(){ run(); busy = false; }); }).observe(specs, {childList: true, subtree: true, characterData: true}); }
})();
</script>
    <?php
}, 1);
