<?php
/**
 * Plugin Name: OMGGamer brands page
 * Description: /collections/brands/ lists every brand with products: game publishers (the /publishers/{name}/ pages) and
 *              hardware brands (the /brand/{name}/ pages), A to Z with a filter box. Each brand opens the same product
 *              archive as the other collections.
 * Version: 1.0.0
 */

if (!defined('ABSPATH')) {
    exit;
}

final class OMG_Brands_Index
{
    private const VAR = 'omg_brands';
    private const CACHE = 'omg_brands_index';

    public static function init(): void
    {
        add_action('init', [__CLASS__, 'rewrite']);
        add_filter('query_vars', static fn ($v) => array_merge($v, [self::VAR]));
        add_action('template_redirect', [__CLASS__, 'render'], 1);
        add_filter('redirect_canonical', static fn ($url) => get_query_var(self::VAR) ? false : $url);
        foreach (['created_term', 'edited_term', 'delete_term'] as $hook) {
            add_action($hook, static fn () => delete_transient(self::CACHE));
        }
        add_action('woocommerce_update_product', static fn () => delete_transient(self::CACHE));
    }

    public static function rewrite(): void
    {
        add_rewrite_rule('^collections/brands/?$', 'index.php?' . self::VAR . '=1', 'top');
        if (get_option('omg_brands_rewrite') !== '1') {
            flush_rewrite_rules(false);
            update_option('omg_brands_rewrite', '1', false);
        }
    }

    /** @return array{publishers: array<int,array>, hardware: array<int,array>} brands that have published products. */
    private static function brands(): array
    {
        $cached = get_transient(self::CACHE);
        if (is_array($cached)) {
            return $cached;
        }
        $out = ['publishers' => [], 'hardware' => []];
        foreach (['publishers' => 'pa_publishers', 'hardware' => 'product_brand'] as $key => $tax) {
            if (!taxonomy_exists($tax)) {
                continue;
            }
            $terms = get_terms(['taxonomy' => $tax, 'hide_empty' => true, 'orderby' => 'name', 'number' => 1000]);
            foreach (is_wp_error($terms) ? [] : $terms as $t) {
                $url = get_term_link($t);
                if (is_wp_error($url)) {
                    continue;
                }
                $out[$key][] = ['name' => html_entity_decode($t->name, ENT_QUOTES), 'url' => $url, 'count' => (int) $t->count];
            }
        }
        set_transient(self::CACHE, $out, 30 * MINUTE_IN_SECONDS);
        return $out;
    }

    private static function letter(string $name): string
    {
        $c = function_exists('mb_substr') ? mb_strtoupper(mb_substr($name, 0, 1, 'UTF-8'), 'UTF-8') : strtoupper(substr($name, 0, 1));
        return preg_match('/^\p{L}$/u', $c) ? $c : '#';
    }

    public static function render(): void
    {
        if (!get_query_var(self::VAR)) {
            return;
        }
        $b = self::brands();
        $total = count($b['publishers']) + count($b['hardware']);
        $title = 'Brands – Shop Games by Publisher and Hardware Brand | OMGGamer';
        $desc = sprintf('Browse %d brands on OMGGamer: game publishers and hardware makers. Pick a brand to see all its keys, accounts and products.', $total);
        $url = home_url('/collections/brands/');

        global $wp_query;
        $wp_query->is_404 = false;
        status_header(200);
        add_filter('pre_get_document_title', static fn () => $title);
        add_filter('body_class', static fn ($c) => array_merge($c, ['omg-brands-page']));
        add_action('wp_head', static function () use ($desc, $url, $b): void {
            echo '<meta name="description" content="' . esc_attr($desc) . '">' . "\n";
            echo '<link rel="canonical" href="' . esc_url($url) . '">' . "\n";
            $items = [];
            $i = 0;
            foreach (array_merge($b['publishers'], $b['hardware']) as $x) {
                $items[] = ['@type' => 'ListItem', 'position' => ++$i, 'name' => $x['name'], 'url' => $x['url']];
            }
            echo '<script type="application/ld+json">' . wp_json_encode([
                '@context' => 'https://schema.org',
                '@type' => 'CollectionPage',
                'name' => 'Brands',
                'url' => $url,
                'description' => $desc,
                'mainEntity' => ['@type' => 'ItemList', 'numberOfItems' => $i, 'itemListElement' => array_slice($items, 0, 200)],
            ], JSON_UNESCAPED_SLASHES | JSON_UNESCAPED_UNICODE) . '</script>' . "\n";
        }, 1);
        nocache_headers();
        header('Cache-Control: public, max-age=0, s-maxage=600');

        get_header();
        echo self::page($b, $total); // phpcs:ignore WordPress.Security.EscapeOutput -- built with esc_* below
        get_footer();
        exit;
    }

    private static function section(string $heading, string $id, array $rows): string
    {
        if (!$rows) {
            return '';
        }
        $groups = [];
        foreach ($rows as $r) {
            $groups[self::letter($r['name'])][] = $r;
        }
        ksort($groups);
        $nav = '';
        $html = '';
        foreach ($groups as $letter => $list) {
            $nav .= '<a href="#' . esc_attr($id . '-' . $letter) . '">' . esc_html($letter) . '</a>';
            $html .= '<div class="omg-br-group" id="' . esc_attr($id . '-' . $letter) . '"><h3>' . esc_html($letter) . '</h3><ul class="omg-br-grid">';
            foreach ($list as $r) {
                $html .= '<li class="omg-br-item" data-name="' . esc_attr(mb_strtolower($r['name'])) . '"><a class="omg-br-card" href="' . esc_url($r['url']) . '">'
                    . '<span class="omg-br-mark" aria-hidden="true">' . esc_html(self::letter($r['name'])) . '</span>'
                    . '<span class="omg-br-name">' . esc_html($r['name']) . '</span>'
                    . '<span class="omg-br-count">' . esc_html(sprintf(_n('%s product', '%s products', $r['count']), number_format_i18n($r['count']))) . '</span></a></li>';
            }
            $html .= '</ul></div>';
        }
        return '<section class="omg-br-section"><h2>' . esc_html($heading) . '</h2><nav class="omg-br-az" aria-label="' . esc_attr($heading) . ' A to Z">' . $nav . '</nav>' . $html . '</section>';
    }

    private static function page(array $b, int $total): string
    {
        $css = '<style id="omg-brands-css">'
            . '.omg-br{max-width:1280px;margin:0 auto;padding:40px 24px 72px;color:#e8e6f2;font-family:Poppins,sans-serif}'
            . '.omg-br-hero{padding:36px 0 24px}.omg-br-kicker{display:block;color:#a78bfa;font:600 13px/1 Poppins,sans-serif;letter-spacing:.08em;text-transform:uppercase;margin-bottom:12px}'
            . '.omg-br h1{margin:0 0 10px;color:#fff;font:700 40px/1.15 Poppins,sans-serif}.omg-br-lead{margin:0;max-width:680px;color:#a9a7b3;font:400 16px/1.6 Poppins,sans-serif}'
            . '.omg-br-find{margin:24px 0 8px;display:block;width:100%;max-width:420px;height:46px;padding:0 16px;border:1px solid #2e2548;border-radius:12px;background:#18181d;color:#fff;font:400 15px Poppins,sans-serif}'
            . '.omg-br-find:focus{outline:2px solid #8b5cf6;outline-offset:2px}'
            . '.omg-br-section{margin-top:36px}.omg-br h2{margin:0 0 14px;color:#fff;font:600 24px/1.3 Poppins,sans-serif}.omg-br h3{margin:22px 0 10px;color:#a78bfa;font:600 16px/1 Poppins,sans-serif}'
            . '.omg-br-az{display:flex;flex-wrap:wrap;gap:6px;margin-bottom:6px}.omg-br-az a{min-width:34px;height:34px;display:inline-flex;align-items:center;justify-content:center;border:1px solid #2e2548;border-radius:8px;background:#18181d;color:#c4b5fd;font:600 13px Poppins,sans-serif;text-decoration:none}'
            . '.omg-br-az a:hover,.omg-br-az a:focus-visible{border-color:#8b5cf6;color:#fff}'
            . '.omg-br-grid{list-style:none;margin:0;padding:0;display:grid;grid-template-columns:repeat(auto-fill,minmax(220px,1fr));gap:12px}'
            . '.omg-br-card{display:flex;align-items:center;gap:12px;padding:14px 16px;border:1px solid #2e2548;border-radius:12px;background:#18181d;text-decoration:none;color:#fff;min-height:64px;transition:border-color .15s,transform .15s}'
            . '.omg-br-card:hover,.omg-br-card:focus-visible{border-color:#8b5cf6;transform:translateY(-1px)}'
            . '.omg-br-mark{flex:0 0 40px;height:40px;border-radius:10px;display:flex;align-items:center;justify-content:center;background:#2a2147;color:#c4b5fd;font:700 18px Poppins,sans-serif}'
            . '.omg-br-name{display:block;font:600 15px/1.3 Poppins,sans-serif;color:#fff}.omg-br-count{display:block;margin-top:2px;font:400 13px/1.3 Poppins,sans-serif;color:#a9a7b3}'
            . '.omg-br-card>span:not(.omg-br-mark){min-width:0}.omg-br-empty{display:none;margin-top:24px;color:#a9a7b3}'
            . '@media(max-width:600px){.omg-br h1{font-size:30px}.omg-br{padding:24px 16px 56px}.omg-br-grid{grid-template-columns:1fr 1fr}.omg-br-card{padding:12px}}'
            . '@media(prefers-reduced-motion:reduce){.omg-br-card{transition:none}}'
            . '</style>';
        $js = '<script>(function(){var f=document.getElementById("omg-br-find");if(!f)return;var items=[].slice.call(document.querySelectorAll(".omg-br-item"));'
            . 'var groups=[].slice.call(document.querySelectorAll(".omg-br-group"));var none=document.getElementById("omg-br-none");'
            . 'f.addEventListener("input",function(){var q=f.value.trim().toLowerCase(),n=0;items.forEach(function(i){var ok=!q||i.getAttribute("data-name").indexOf(q)>-1;i.style.display=ok?"":"none";if(ok)n++;});'
            . 'groups.forEach(function(g){g.style.display=g.querySelector(".omg-br-item:not([style*=\\"none\\"])")?"":"none";});none.style.display=n?"none":"block";});})();</script>';
        $body = '<main class="omg-br" id="omg-brands"><header class="omg-br-hero"><span class="omg-br-kicker">Collections</span><h1>Brands</h1>'
            . '<p class="omg-br-lead">' . esc_html(sprintf('Shop by brand: %d game publishers and hardware makers. Each brand opens its own page with every key, account and product we sell.', $total)) . '</p>'
            . '<label class="screen-reader-text" for="omg-br-find">Find a brand</label><input id="omg-br-find" class="omg-br-find" type="search" placeholder="Find a brand" autocomplete="off"></header>'
            . self::section('Game publishers', 'pub', $b['publishers'])
            . self::section('Hardware brands', 'hw', $b['hardware'])
            . '<p class="omg-br-empty" id="omg-br-none">No brand matches your search.</p></main>';
        return $css . $body . $js;
    }
}

OMG_Brands_Index::init();
