<?php
/**
 * Plugin Name: OMGGamer product page controls
 * Description: Price history with a month filter (1, 2, 3, 6, 12 months or all), the languages fact limited to two
 *              lines with Show all / Show less, and no "N sold" count under the title.
 * Version: 1.0.0
 */

if (!defined('ABSPATH')) {
    exit;
}

add_action('wp_footer', static function (): void {
    if (!function_exists('is_product') || !is_product()) {
        return;
    }
    ?>
<style id="omg-product-controls">
html body #omg-dg #omg-ph .omg-seg{display:flex;flex-wrap:wrap;gap:6px;background:transparent;border:0;padding:0}
html body #omg-dg #omg-ph .omg-seg button{min-height:34px;padding:0 14px;border-radius:999px;border:1px solid #3b3256;background:#1c1631;color:#c9c3dc;font:500 12px/1 Poppins,sans-serif;cursor:pointer}
html body #omg-dg #omg-ph .omg-seg button:hover{border-color:#8b5cf6;color:#fff}
html body #omg-dg #omg-ph .omg-seg button.is-on{background:#7c3aed;border-color:#7c3aed;color:#fff}
html body #omg-dg #omg-ph .omg-seg button:focus-visible{outline:2px solid #c4b5fd;outline-offset:2px}
html body #omg-dg #omg-dg-spec-languages .omg-dg-spec-v.omg-clamp{display:-webkit-box;-webkit-box-orient:vertical;-webkit-line-clamp:2;overflow:hidden}
html body #omg-dg #omg-dg-spec-languages .omg-more{grid-column:3;justify-self:start;margin:4px 0 0;padding:4px 0;border:0;background:none;color:#a78bfa;font:500 13px/1.2 Poppins,sans-serif;cursor:pointer}
html body #omg-dg #omg-dg-spec-languages .omg-more:hover{color:#d8b4fe;text-decoration:underline}
html body #omg-dg #omg-dg-stats .omg-sold-hidden{display:none!important}
</style>
<script id="omg-product-controls-js">
(function(){
  var $ = function(s, r){ return (r || document).querySelector(s); };
  var all$ = function(s, r){ return Array.prototype.slice.call((r || document).querySelectorAll(s)); };
  var MONTHS = ['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'];

  /* ---------- no sales count under the title ---------- */
  function hideSold(){
    var box = $('#omg-dg-stats'); if (!box) return;
    all$('*', box).concat([box]).forEach(function(el){
      if (el !== box && /^\s*[\d.,]+\s*\+?\s*sold\s*$/i.test(el.textContent)) el.classList.add('omg-sold-hidden');
    });
    Array.prototype.slice.call(box.childNodes).forEach(function(n){ if (n.nodeType === 3 && /sold/i.test(n.textContent)) n.textContent = ''; });
  }

  /* ---------- languages: two lines, the rest on request ---------- */
  function languages(){
    var row = $('#omg-dg-spec-languages'); if (!row) return;
    var v = $('.omg-dg-spec-v', row); if (!v || $('.omg-more', row)) return;
    v.classList.add('omg-clamp');
    if (v.scrollHeight <= v.clientHeight + 2) { v.classList.remove('omg-clamp'); return; }
    var count = v.textContent.split(',').filter(function(s){ return s.trim(); }).length;
    var b = document.createElement('button'); b.type = 'button'; b.className = 'omg-more'; b.setAttribute('aria-expanded', 'false');
    var label = 'Show all ' + count + ' languages'; b.textContent = label;
    b.addEventListener('click', function(){
      var open = v.classList.toggle('omg-clamp') === false;
      b.setAttribute('aria-expanded', open ? 'true' : 'false'); b.textContent = open ? 'Show less' : label;
    });
    row.appendChild(b);
  }

  /* ---------- price history with a month filter ----------
     Takes over the template's chart: its script finds no data under the old id and leaves the pane alone. */
  var data = $('#omg-ph-data'), host = $('#omg-ph'), all = [];
  if (data && host) {
    var h = {}; try { h = JSON.parse(data.textContent.trim() || '{}') || {}; } catch (e) {}
    all = Object.keys(h).sort().map(function(k){ var p = k.split('-'); return { y: p[0], month: MONTHS[parseInt(p[1], 10) - 1], p: parseFloat(h[k]) }; }).filter(function(x){ return x.p > 0 && x.month; });
    if (all.length > 1) data.id = 'omg-ph-source';
  }
  function chart(){
    if (all.length < 2 || !host) return;
    var range = all.length, cur = '$';
    var r2 = function(n){ return Math.round(n * 100) / 100; };
    var esc = function(s){ var d = document.createElement('div'); d.textContent = s == null ? '' : String(s); return d.innerHTML; };
    var money = function(n){ return cur + Number(n).toFixed(2); };
    var spec = function(id){ var e = $('#omg-dg-spec-' + id + ' .omg-dg-spec-v'); return e ? e.textContent.trim() : ''; };
    var choices = [1, 2, 3, 6, 12].filter(function(n){ return n < all.length; });
    function draw(){
      var priceEl = $('#omg-dg [data-omg-price]'), txt = priceEl ? priceEl.textContent.trim() : '';
      cur = (txt.match(/^[^0-9]+/) || [cur])[0];
      var now = parseFloat(txt.replace(/[^0-9.]/g, '')) || all[all.length - 1].p;
      var ed = $('#omg-dg .omg-ed-card.is-active .omg-ed-name');
      var what = [ed ? ed.textContent.trim() : '', spec('region')].filter(Boolean).join(' · ');
      var pts = all.slice(-range), prices = pts.map(function(x){ return x.p; });
      var lo = Math.min.apply(null, prices), hi = Math.max.apply(null, prices), span = (hi - lo) || 1;
      var avg = r2(prices.reduce(function(a, b){ return a + b; }, 0) / prices.length);
      var loI = prices.indexOf(lo), hiI = prices.indexOf(hi), n = pts.length;
      var xy = pts.map(function(x, i){ return [n === 1 ? 50 : r2(i / (n - 1) * 100), hi === lo ? 50 : r2(14 + (hi - x.p) / span * 72)]; });
      var path = n === 1 ? [[0, xy[0][1]], [100, xy[0][1]]] : xy;
      var line = path.map(function(p){ return p.join(','); }).join(' ');
      var dots = pts.map(function(x, i){
        var isNow = i === n - 1, low = i === loI && !isNow, high = i === hiI, key = isNow || low;
        var prev = pts[i - 1], next = pts[i + 1], valley = (!prev || prev.p > x.p) && (!next || next.p > x.p) && !!(prev || next);
        var size = key ? 12 : 8, fill = isNow ? '#7C3AED' : low ? '#0E9F6E' : '#FFFFFF', ring = key ? '#FFFFFF' : '#7C3AED';
        var fg = key ? '#FFFFFF' : high ? '#0D0619' : '#8A84A0', bg = isNow ? '#7C3AED' : low ? '#0E9F6E' : '#FFFFFF';
        return '<span class="omg-ph-pt" style="left:' + xy[i][0] + '%;top:' + xy[i][1] + '%"><b style="' + (valley ? 'top:14px' : 'bottom:14px') + ';color:' + fg + ';background:' + bg + ';padding:' + (key ? '4px 6px' : '2px 4px') + '">' + money(x.p) + '</b><i style="width:' + size + 'px;height:' + size + 'px;background:' + fill + ';border-color:' + ring + ';box-shadow:0 0 0 ' + (key ? '4px' : '0') + ' rgba(124,58,237,.15)"></i></span>';
      }).join('');
      var axis = pts.map(function(x, i){
        var tr = n === 1 ? 'translateX(-50%)' : i === 0 ? 'none' : i === n - 1 ? 'translateX(-100%)' : 'translateX(-50%)';
        return '<span style="left:' + xy[i][0] + '%;transform:' + tr + ';color:' + (i === n - 1 ? '#f4f2fb' : '#8A84A0') + ';font-weight:' + (i === n - 1 ? 600 : 400) + '">' + x.month + '</span>';
      }).join('');
      var label = function(k){ return k + (k === 1 ? ' month' : ' months'); };
      var seg = '<div class="omg-seg" role="group" aria-label="Months shown">' + choices.map(function(k){ return '<button type="button" data-r="' + k + '" aria-pressed="' + (k === range) + '" class="' + (k === range ? 'is-on' : '') + '">' + label(k) + '</button>'; }).join('') + '<button type="button" data-r="' + all.length + '" aria-pressed="' + (range === all.length) + '" class="' + (range === all.length ? 'is-on' : '') + '">All (' + label(all.length) + ')</button></div>';
      host.innerHTML =
        '<div class="omg-ph-head"><div><h3>Price by month</h3><p>Lowest price each month' + (what ? ' for ' + esc(what) : '') + '</p></div>' + seg + '</div>' +
        '<div class="omg-ph-stats"><div class="omg-ph-stat is-now"><span>Current</span><strong>' + money(now) + '</strong></div><div class="omg-ph-stat is-low"><span>Lowest · ' + pts[loI].month + '</span><strong>' + money(lo) + '</strong></div><div class="omg-ph-stat"><span>Average</span><strong>' + money(avg) + '</strong></div><div class="omg-ph-stat"><span>Highest · ' + pts[hiI].month + '</span><strong>' + money(hi) + '</strong></div></div>' +
        '<div class="omg-ph-chart"><svg viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true"><defs><linearGradient id="omgPhFill" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#7C3AED" stop-opacity=".22"/><stop offset="1" stop-color="#7C3AED" stop-opacity="0"/></linearGradient></defs><path d="M0,100 L' + path.map(function(p){ return p.join(','); }).join(' L') + ' L100,100 Z" fill="url(#omgPhFill)"/><polyline points="' + line + '" fill="none" stroke="#7C3AED" stroke-width="2.5" stroke-linejoin="round" stroke-linecap="round" vector-effect="non-scaling-stroke"/></svg>' + dots + '</div>' +
        '<div class="omg-ph-axis">' + axis + '</div>' +
        '<div class="omg-ph-legend"><span><i style="width:16px;height:3px;border-radius:2px;background:#7C3AED"></i>Price</span><span><i style="width:10px;height:10px;border-radius:50%;background:#7C3AED"></i>This month</span><span><i style="width:10px;height:10px;border-radius:50%;background:#0E9F6E"></i>Lowest</span><span class="omg-ph-note">Prices include all marketplace fees.</span></div>';
      all$('.omg-seg button', host).forEach(function(b){ b.addEventListener('click', function(){ range = parseInt(b.getAttribute('data-r'), 10); draw(); }); });
    }
    draw();
    var pane = host.closest('.tab-pane'), tabs = $('#omg-dg-tabs');
    if (pane && tabs) { var i = all$('.tab-pane', tabs).indexOf(pane), t = all$('.tab-title', tabs)[i]; if (t) t.addEventListener('click', function(){ setTimeout(draw, 0); }); }
    setTimeout(draw, 1500); // once the buy box has filled in the current price
  }

  function run(){ hideSold(); languages(); }
  function start(){ chart(); run(); setTimeout(run, 600); }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start); else start();
  window.addEventListener('load', run);
  var stats = $('#omg-dg-stats');
  if (stats && window.MutationObserver) new MutationObserver(hideSold).observe(stats, { childList: true, subtree: true });
})();
</script>
    <?php
}, 1);
