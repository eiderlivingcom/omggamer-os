<?php
/**
 * Plugin Name: OMGGamer product page extras
 * Description: FAQ tab from the OMGGamer OS AI content (meta omg_faq, with FAQPage structured data), the star
 *              rating shown above the offer badges on game keys and accounts, and a dark "Write a review" button.
 * Version: 1.2.1
 */

if (!defined('ABSPATH')) {
    exit;
}

final class OMG_Product_Extras
{
    /** Game keys, DLC and accounts: the rating goes above the "Limited offer" row. */
    private const RATING_FIRST = ['game', 'dlc', 'game_account'];

    public static function init(): void
    {
        add_action('wp_head', [__CLASS__, 'schema'], 30);
        add_action('wp_head', [__CLASS__, 'early_css'], 5);
        // Descriptions written in Markdown (AI text pasted or saved in the editor) show as real headings.
        add_filter('the_content', [__CLASS__, 'markdown_content'], 8);
        add_filter('woocommerce_short_description', [__CLASS__, 'markdown_content'], 8);
        add_action('wp_footer', [__CLASS__, 'footer'], 1);
    }

    /** @return array<int, array{q: string, a: string}> */
    private static function faq(int $id): array
    {
        $items = json_decode((string) get_post_meta($id, 'omg_faq', true), true);
        $out = [];
        foreach (is_array($items) ? $items : [] as $row) {
            $q = is_array($row) ? trim((string) ($row['q'] ?? '')) : '';
            $a = is_array($row) ? trim((string) ($row['a'] ?? '')) : '';
            if ($q !== '' && $a !== '') {
                $out[] = ['q' => $q, 'a' => $a];
            }
        }
        return $out;
    }

    private static function product_id(): int
    {
        return (function_exists('is_product') && is_product()) ? (int) get_queried_object_id() : 0;
    }

    /** Markdown in a product text -> HTML (## h2, ### h3, lists, tables, **bold**); other text is untouched. */
    public static function markdown_content($content)
    {
        // Bricks renders the product page through its template, so the current post can be the template.
        $product_page = (function_exists('is_product') && is_product()) || get_post_type() === 'product';
        if (!is_string($content) || $content === '' || !$product_page) {
            return $content;
        }
        if (!preg_match('/^\s{0,3}#{1,6}\s+\S|\*\*[^*\n]+\*\*|^\s*\|.+\|\s*$/m', $content)) {
            return $content;
        }
        if (preg_match('/<(h[1-6]|ul|ol|table|p)\b/i', $content)) {
            return $content; // already HTML
        }
        return self::markdown($content);
    }

    private static function inline(string $t): string
    {
        $t = esc_html(trim($t));
        $t = preg_replace('/\[([^\]]+)\]\([^)]*\)/', '$1', $t);
        $t = preg_replace('/\*\*(.+?)\*\*/', '<strong>$1</strong>', $t);
        $t = preg_replace('/(?<![*\w])\*(?!\s)(.+?)(?<!\s)\*(?![*\w])/', '<em>$1</em>', $t);
        $t = preg_replace('/`([^`]+)`/', '$1', $t);
        return str_replace('**', '', $t);
    }

    private static function cells(string $row): array
    {
        return array_map('trim', explode('|', trim(trim($row), '|')));
    }

    public static function markdown(string $text): string
    {
        $lines = preg_split('/\r\n|\r|\n/', $text);
        $out = '';
        $para = [];
        $list = '';
        $flush = static function () use (&$out, &$para, &$list): void {
            if ($para) {
                $out .= '<p>' . self::inline(implode(' ', $para)) . '</p>';
                $para = [];
            }
            if ($list) {
                $out .= '</' . $list . '>';
                $list = '';
            }
        };
        $sep = '/^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/';
        $n = count($lines);
        for ($i = 0; $i < $n; $i++) {
            $line = $lines[$i];
            if (trim($line) === '' || preg_match('/^\s*([-*_\x{2014}\x{2013}=]\s*)+$/u', $line)) {
                $flush();
                continue;
            }
            if (preg_match('/^\s{0,3}(#{1,6})\s+(.*?)\s*#*\s*$/', $line, $h)) {
                $flush();
                $lv = min(4, max(2, strlen($h[1])));
                $out .= '<h' . $lv . '>' . self::inline($h[2]) . '</h' . $lv . '>';
                continue;
            }
            if (strpos(ltrim($line), '|') === 0) {
                $flush();
                $rows = [];
                while ($i < $n && strpos(ltrim($lines[$i]), '|') === 0) {
                    $rows[] = $lines[$i++];
                }
                $i--;
                $head = (count($rows) > 1 && preg_match($sep, $rows[1])) ? self::cells($rows[0]) : null;
                $body = array_filter($head ? array_slice($rows, 2) : $rows, static fn ($r) => !preg_match($sep, $r));
                $out .= '<table>';
                if ($head) {
                    $out .= '<thead><tr>' . implode('', array_map(static fn ($c) => '<th>' . self::inline($c) . '</th>', $head)) . '</tr></thead>';
                }
                $out .= '<tbody>';
                foreach ($body as $r) {
                    $out .= '<tr>' . implode('', array_map(static fn ($c) => '<td>' . self::inline($c) . '</td>', self::cells($r))) . '</tr>';
                }
                $out .= '</tbody></table>';
                continue;
            }
            if (preg_match('/^\s*(?:[-*+\x{2022}\x{2013}\x{2014}])\s+(.*)$/u', $line, $b) || preg_match('/^\s*\d{1,2}[.)]\s+(.*)$/', $line, $o)) {
                $tag = !empty($b) ? 'ul' : 'ol';
                $item = !empty($b) ? $b[1] : $o[1];
                if ($para) {
                    $out .= '<p>' . self::inline(implode(' ', $para)) . '</p>';
                    $para = [];
                }
                if ($list !== $tag) {
                    if ($list) {
                        $out .= '</' . $list . '>';
                    }
                    $out .= '<' . $tag . '>';
                    $list = $tag;
                }
                $out .= '<li>' . self::inline($item) . '</li>';
                $b = $o = [];
                continue;
            }
            if ($list) {
                $out .= '</' . $list . '>';
                $list = '';
            }
            $para[] = trim($line);
        }
        $flush();
        return $out;
    }

    /** Related games: WooCommerce's plain list (white cards) stays invisible until the page script swaps in the
     *  dark cards, so it never flashes. Its space is kept, so nothing jumps. */
    public static function early_css(): void
    {
        if (!self::product_id()) {
            return;
        }
        echo '<style id="omg-related-noflash">html body #omg-dg-related-slot .brxe-product-related ul.products{visibility:hidden}'
            . 'html body #omg-dg-related-slot .brxe-product-related.omg-rel-plain ul.products{visibility:visible}'
            . 'html body #omg-dg #omg-dg-related-slot li.product{background:#1a1430!important;border-color:#2e2548!important}</style>' . "\n";
    }

    public static function schema(): void
    {
        $id = self::product_id();
        $faq = $id ? self::faq($id) : [];
        if (!$faq) {
            return;
        }
        $data = [
            '@context' => 'https://schema.org',
            '@type' => 'FAQPage',
            'mainEntity' => array_map(static fn (array $f): array => [
                '@type' => 'Question',
                'name' => $f['q'],
                'acceptedAnswer' => ['@type' => 'Answer', 'text' => $f['a']],
            ], $faq),
        ];
        echo '<script type="application/ld+json" id="omg-faq-schema">' . wp_json_encode($data, JSON_UNESCAPED_SLASHES | JSON_UNESCAPED_UNICODE) . "</script>\n";
    }

    public static function footer(): void
    {
        $id = self::product_id();
        if (!$id) {
            return;
        }
        $faq = self::faq($id);
        $type = (string) get_post_meta($id, '_omg_product_type', true);
        $pane = '';
        if ($faq) {
            $pane = '<h2 class="omg-faq-h">Frequently asked questions</h2>';
            foreach ($faq as $i => $f) {
                $pane .= '<details class="omg-faq-item"' . ($i === 0 ? ' open' : '') . '><summary><h3>' . esc_html($f['q']) . '</h3></summary><p>' . nl2br(esc_html($f['a'])) . '</p></details>';
            }
        }
        ?>
<style id="omg-product-extras">
html body #omg-dg .omg-rv-write{background:#241a3d!important;border:1px solid #3b3256!important;color:#f4f2fb!important}
html body #omg-dg .omg-rv-write:hover,html body #omg-dg .omg-rv-write:focus-visible{background:#2d2150!important;border-color:#8b5cf6!important;color:#fff!important}
html body #omg-dg #omg-dg-faq-pane .omg-faq-h{font:600 20px/1.3 Poppins,sans-serif;color:#f4f2fb;margin:0 0 16px}
html body #omg-dg #omg-dg-faq-pane .omg-faq-item{border:1px solid #2e2548;border-radius:12px;background:#1a1430;margin:0 0 10px;overflow:hidden}
html body #omg-dg #omg-dg-faq-pane .omg-faq-item summary{list-style:none;cursor:pointer;display:flex;align-items:center;justify-content:space-between;gap:16px;padding:14px 18px}
html body #omg-dg #omg-dg-faq-pane .omg-faq-item summary::-webkit-details-marker{display:none}
html body #omg-dg #omg-dg-faq-pane .omg-faq-item summary::after{content:"";flex:0 0 10px;width:10px;height:10px;border-right:2px solid #a78bfa;border-bottom:2px solid #a78bfa;transform:rotate(45deg);transition:transform .2s ease}
html body #omg-dg #omg-dg-faq-pane .omg-faq-item[open] summary::after{transform:rotate(-135deg)}
html body #omg-dg #omg-dg-faq-pane .omg-faq-item h3{font:600 15px/1.4 Poppins,sans-serif;color:#f4f2fb;margin:0}
html body #omg-dg #omg-dg-faq-pane .omg-faq-item p{margin:0;padding:0 18px 16px;color:#c9c3dc;font-size:14px;line-height:1.65}
html body #omg-dg #omg-dg-faq-pane .omg-faq-item summary:focus-visible{outline:2px solid #8b5cf6;outline-offset:-2px}
</style>
<script id="omg-product-extras-js">
(function(){
  // Before the tabs script starts (it pairs titles and panes by position): FAQ becomes the last tab.
  var pane = <?php echo wp_json_encode($pane); ?>;
  var tabs = document.getElementById('omg-dg-tabs');
  if (pane && tabs && !document.getElementById('omg-dg-faq-pane')) {
    var menu = tabs.querySelector('.tab-menu'), content = tabs.querySelector('.tab-content');
    if (menu && content) {
      var t = document.createElement('div');
      t.id = 'omg-dg-faq-tab'; t.className = 'brxe-div tab-title'; t.setAttribute('role', 'tab');
      t.setAttribute('aria-selected', 'false'); t.setAttribute('tabindex', '-1'); t.setAttribute('aria-controls', 'omg-dg-faq-pane');
      t.innerHTML = '<span class="brxe-text-basic">FAQ</span>';
      var p = document.createElement('div');
      p.id = 'omg-dg-faq-pane'; p.className = 'brxe-block tab-pane'; p.setAttribute('role', 'tabpanel');
      p.setAttribute('aria-labelledby', 'omg-dg-faq-tab'); p.setAttribute('tabindex', '0');
      p.innerHTML = pane;
      menu.appendChild(t); content.appendChild(p);
    }
  }
  // Game keys and accounts: the star rating sits above the offer badges. Known from the OS product type, else
  // from the page's own "Type" fact (filled in by the page script, so checked again once the page has loaded).
  var osType = <?php echo wp_json_encode($type); ?>, first = <?php echo wp_json_encode(self::RATING_FIRST); ?>;
  function ratingFirst(){
    var rating = document.getElementById('omg-dg-rating-slot'), pills = document.getElementById('omg-dg-pills');
    if (!rating || !pills || !pills.parentNode || rating.classList.contains('omg-rating-first')) return;
    var ty = document.getElementById('omg-dg-spec-type');
    var txt = ty ? ((ty.querySelector('.omg-dg-spec-v') || ty).textContent || '').toLowerCase() : '';
    var ok = osType ? first.indexOf(osType) !== -1 : (/key|account/.test(txt) && !/gift/.test(txt));
    if (!ok) return;
    pills.parentNode.insertBefore(rating, pills); rating.classList.add('omg-rating-first');
  }
  ratingFirst();
  // Related games: if the dark cards never arrive (request failed), show the plain list after all.
  window.addEventListener('load', function(){ setTimeout(function(){
    var box = document.querySelector('#omg-dg-related-slot .brxe-product-related');
    if (box && box.querySelector('ul.products')) box.classList.add('omg-rel-plain');
  }, 4000); });
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', ratingFirst);
  window.addEventListener('load', ratingFirst);
})();
</script>
        <?php
    }
}

OMG_Product_Extras::init();
