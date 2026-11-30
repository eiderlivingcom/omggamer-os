<?php
if (!defined('ABSPATH')) {
    exit;
}

/**
 * Create or update one WooCommerce product from an OMGGamer OS payload.
 *
 * Mapping: the product carries meta _omg_external_id (the OMGGamer OS product ID); each variation carries
 * _omg_variant_id. Lookups go through that meta, so the same product is never created twice.
 * Only fields OMGGamer OS owns are written. Orders, reviews, Dokan settings and anything not in the
 * payload are left alone. Products are never deleted; variations that disappear are set to private.
 */
class OMG_Connector_Products
{
    const STATUSES = ['draft', 'pending', 'publish', 'private'];

    private $warnings = [];

    public static function find_by_external($external_id)
    {
        global $wpdb;
        $id = $wpdb->get_var($wpdb->prepare(
            "SELECT pm.post_id FROM {$wpdb->postmeta} pm JOIN {$wpdb->posts} p ON p.ID = pm.post_id
             WHERE pm.meta_key = '_omg_external_id' AND pm.meta_value = %s AND p.post_type = 'product'
             ORDER BY p.ID ASC LIMIT 1",
            (string) $external_id
        ));
        return $id ? (int) $id : 0;
    }

    private static function find_variation($parent_id, $variant_id)
    {
        global $wpdb;
        $id = $wpdb->get_var($wpdb->prepare(
            "SELECT pm.post_id FROM {$wpdb->postmeta} pm JOIN {$wpdb->posts} p ON p.ID = pm.post_id
             WHERE pm.meta_key = '_omg_variant_id' AND pm.meta_value = %s AND p.post_parent = %d
             AND p.post_type = 'product_variation' LIMIT 1",
            (string) $variant_id,
            (int) $parent_id
        ));
        return $id ? (int) $id : 0;
    }

    public function upsert(array $p)
    {
        $this->warnings = [];
        $external_id = sanitize_text_field($p['external_id'] ?? '');
        if ($external_id === '' || empty($p['name'])) {
            return new WP_Error('omg_invalid', 'external_id and name are required.', ['status' => 422]);
        }
        $variants = array_values(array_filter((array) ($p['variants'] ?? []), 'is_array'));
        if (!$variants) {
            return new WP_Error('omg_invalid', 'At least one variant is required.', ['status' => 422]);
        }
        $status = in_array($p['status'] ?? 'draft', self::STATUSES, true) ? $p['status'] : 'draft';
        $want_variable = count($variants) > 1;

        $id = self::find_by_external($external_id);
        $created = false;
        // A product that is live on the store keeps everything the store has (title, descriptions, images, video,
        // attributes, categories, tags, SEO): OMGGamer OS only updates its prices and stock.
        if ($id && get_post_status($id) === 'publish' && self::content_locked() && empty($p['replace_content'])) {
            // Identifiers (listing group, platform, SKU series...) are not content: keep them in step.
            foreach ((array) ($p['meta'] ?? []) as $k => $val) {
                update_post_meta($id, '_omg_' . sanitize_key($k), is_scalar($val) ? (string) $val : wp_json_encode($val));
            }
            return $this->update_live_prices($id, $variants, (string) ($p['sku'] ?? ''), !empty($p['prune_variations']));
        }
        if ($id && get_post_status($id) === 'trash') {
            wp_untrash_post($id);
        }
        if ($id) {
            $current_type = WC_Product_Factory::get_product_type($id);
            $target = $want_variable ? 'variable' : 'simple';
            if ($current_type !== $target && in_array($current_type, ['simple', 'variable'], true)) {
                wp_set_object_terms($id, $target, 'product_type');
                wc_delete_product_transients($id);
            }
            $product = wc_get_product($id);
        } else {
            $product = $want_variable ? new WC_Product_Variable() : new WC_Product_Simple();
            $created = true;
            $product->set_virtual(true); // digital goods; only set on create
            if (!empty($p['slug'])) {
                $product->set_slug(sanitize_title($p['slug']));
            }
        }
        if (!$product) {
            return new WP_Error('omg_load_failed', 'Could not load the WooCommerce product.', ['status' => 500]);
        }

        // keep_title: new content for a live product replaces its texts, not the title it is known by.
        if (!($id && !empty($p['keep_title']))) {
            $product->set_name(wp_strip_all_tags((string) $p['name']));
        }
        if (array_key_exists('description', $p)) {
            $product->set_description(wp_kses_post((string) $p['description']));
        }
        if (array_key_exists('short_description', $p)) {
            $product->set_short_description(wp_kses_post((string) $p['short_description']));
        }
        // A new listing of a game that already has a store page (separate listings per platform / edition /
        // region / type): start from the main page's texts when OMGGamer OS sends none.
        $group = (string) ($p['meta']['listing_group'] ?? '');
        if ($created && $group !== '' && $group !== $external_id) {
            $main = self::find_by_external($group);
            $source = $main ? wc_get_product($main) : null;
            if ($source) {
                if (trim((string) ($p['description'] ?? '')) === '') {
                    $product->set_description($source->get_description());
                }
                if (trim((string) ($p['short_description'] ?? '')) === '') {
                    $product->set_short_description($source->get_short_description());
                }
                if (empty($p['categories'])) {
                    $product->set_category_ids($source->get_category_ids());
                }
                if (empty($p['images']) && $source->get_image_id()) {
                    $product->set_image_id($source->get_image_id());
                    $product->set_gallery_image_ids($source->get_gallery_image_ids());
                }
            }
        }
        $product->set_status($status);
        if (!empty($p['categories'])) {
            $product->set_category_ids($this->category_ids((array) $p['categories']));
        }
        if (isset($p['tags'])) {
            $product->set_tag_ids($this->tag_ids((array) $p['tags']));
        }

        // Display attributes (developer, publisher, genre...) plus variation dimensions.
        $dims = $this->dimensions($variants);
        $product->set_attributes($this->attributes((array) ($p['attributes'] ?? []), $dims, $want_variable));

        if (!$want_variable) {
            $v = $variants[0];
            $this->apply_sku($product, $v['sku'] ?? '');
            $this->apply_price($product, $v);
        } elseif (!empty($p['sku'])) {
            $this->apply_sku($product, $p['sku']); // the game code (OMG-G004218) on the parent product
        }
        $product_id = $product->save();
        if (!$product_id) {
            return new WP_Error('omg_save_failed', 'WooCommerce did not save the product.', ['status' => 500]);
        }
        update_post_meta($product_id, '_omg_external_id', $external_id);
        update_post_meta($product_id, '_omg_synced_at', gmdate('c'));
        if (!empty($p['meta']) && is_array($p['meta'])) {
            foreach ($p['meta'] as $k => $val) {
                $key = '_omg_' . sanitize_key($k);
                update_post_meta($product_id, $key, is_scalar($val) ? (string) $val : wp_json_encode($val));
            }
        }
        if ($created) {
            $this->assign_author($product_id);
        }

        $variation_ids = [];
        if ($want_variable) {
            $variation_ids = $this->sync_variations($product_id, $variants, $dims);
            WC_Product_Variable::sync($product_id);
        } else {
            update_post_meta($product_id, '_omg_variant_id', sanitize_text_field($variants[0]['variant_id'] ?? ''));
            $variation_ids[(string) ($variants[0]['variant_id'] ?? '')] = $product_id;
        }

        $this->sync_images($product_id, (array) ($p['images'] ?? []));
        $this->seo($product_id, (array) ($p['seo'] ?? []));
        if (isset($p['content_meta']) && is_array($p['content_meta'])) {
            $this->content_meta($product_id, $p['content_meta']);
        }
        wc_delete_product_transients($product_id);

        return [
            'ok' => true,
            'product_id' => $product_id,
            'created' => $created,
            'type' => $want_variable ? 'variable' : 'simple',
            'status' => get_post_status($product_id),
            'permalink' => get_permalink($product_id),
            'variations' => $variation_ids,
            'warnings' => $this->warnings,
        ];
    }

    public function set_status($external_id, $status)
    {
        $id = self::find_by_external($external_id);
        if (!$id) {
            return new WP_Error('omg_not_found', 'No WooCommerce product is mapped to this OMGGamer product.', ['status' => 404]);
        }
        if (!in_array($status, self::STATUSES, true)) {
            return new WP_Error('omg_invalid', 'Unknown status.', ['status' => 422]);
        }
        $product = wc_get_product($id);
        $product->set_status($status);
        $product->save();
        return ['ok' => true, 'product_id' => $id, 'status' => $status];
    }

    /** Published products: content is managed on the store, only prices change (default on). */
    public static function content_locked()
    {
        return (int) get_option('omg_connector_lock_published', 1) === 1;
    }

    /**
     * Prices, stock and options of a published product. Its content (title, texts, images, video, categories, SEO)
     * stays as it is on the store. Variants are matched by OMGGamer variant ID, else by options; an option the store
     * does not have yet (a new region or edition) is added. With $prune (one listing per platform) options of other
     * platforms are moved to the trash, never deleted (orders may reference them), and come back when the game is
     * one listing again.
     */
    private function update_live_prices($product_id, array $variants, $product_sku = '', $prune = false)
    {
        $variable = WC_Product_Factory::get_product_type($product_id) === 'variable';
        if ($variable) {
            $parent = wc_get_product($product_id);
            if ($parent) {
                // SKUs are identifiers, not content: keep them in step with OMGGamer OS.
                if ($product_sku !== '') {
                    $this->apply_sku($parent, $product_sku);
                }
                $this->refresh_option_attributes($parent, $variants, $prune);
                $parent->save();
            }
        }
        $map = [];
        foreach ($variants as $i => $v) {
            $vid = sanitize_text_field($v['variant_id'] ?? '');
            $target_id = $variable ? self::find_variation($product_id, $vid) : $product_id;
            if ($variable && !$target_id) {
                $target_id = $this->variation_by_options($product_id, (array) ($v['attributes'] ?? []));
            }
            if ($variable && !$target_id && $vid !== '') {
                $new = new WC_Product_Variation();
                $new->set_parent_id($product_id);
                $new->set_virtual(true);
                $new->set_attributes($this->variation_attributes($v));
                $new->set_menu_order($i);
                $target_id = $new->save();
            }
            if ($variable && $target_id) {
                update_post_meta($target_id, '_omg_variant_id', $vid); // remember the mapping
            }
            if (!$variable && count($variants) > 1) {
                $this->warnings[] = 'The store has this product as a single item; only the first price was updated.';
            }
            $target = $target_id ? wc_get_product($target_id) : null;
            if (!$target) {
                $this->warnings[] = 'No matching option on the store for ' . implode(' / ', array_map('strval', (array) ($v['attributes'] ?? []))) . '.';
                continue;
            }
            if ($variable && get_post_status($target_id) === 'trash') {
                wp_untrash_post($target_id); // set aside for another platform's listing earlier, back now
                $target = wc_get_product($target_id);
            }
            if ($variable && $target->get_status() !== 'publish') {
                $target->set_status('publish'); // hidden earlier (other platform / no longer sold) and back now
            }
            if ($variable) {
                // The option's choices (Platform, Region, Type...) are structure, not content: keep them in step,
                // e.g. existing Key options get "Type: Key" once the game also sells Gift links.
                $target->set_attributes($this->variation_attributes($v));
            }
            $this->apply_sku($target, $v['sku'] ?? '');
            $this->apply_price($target, $v);
            $target->save();
            $map[$vid] = $target_id;
            if (!$variable) {
                break;
            }
        }
        if ($variable && $prune) {
            $keep = array_map('intval', array_values($map));
            // Every variation, private ones included (get_children() lists only visible ones).
            $all = get_posts(['post_type' => 'product_variation', 'post_parent' => $product_id, 'post_status' => ['publish', 'private', 'draft', 'pending', 'trash'], 'numberposts' => -1, 'fields' => 'ids']);
            foreach ($all as $child_id) {
                if (in_array((int) $child_id, $keep, true) || get_post_meta($child_id, '_omg_variant_id', true) === '') {
                    continue;
                }
                // The option may now be its own listing: free its SKU (WooCommerce keeps trashed SKUs taken).
                $child = wc_get_product($child_id);
                if ($child && $child->get_sku() !== '') {
                    $child->set_sku('');
                    $child->save();
                }
                // Trash, not private: WooCommerce still lists private variations' options in the dropdowns.
                // Trashed variations stay in the database (orders keep their link) and come back on fold-back.
                if (get_post_status($child_id) !== 'trash') {
                    wp_trash_post($child_id);
                }
            }
        }
        if ($variable) {
            WC_Product_Variable::sync($product_id);
        }
        update_post_meta($product_id, '_omg_synced_at', gmdate('c'));
        wc_delete_product_transients($product_id);
        return [
            'ok' => true,
            'product_id' => $product_id,
            'created' => false,
            'locked' => true,
            'type' => $variable ? 'variable' : 'simple',
            'status' => get_post_status($product_id),
            'permalink' => get_permalink($product_id),
            'variations' => $map,
            'warnings' => $this->warnings,
        ];
    }

    /**
     * The option lists (Platform, Region, Edition...) of a live variable product. Adds values the variants need;
     * with $prune they become exactly the values sent. Other attributes (developer, genre...) are left alone.
     */
    private function refresh_option_attributes($parent, array $variants, $prune)
    {
        $attrs = $parent->get_attributes();
        $pos = count($attrs);
        $dims = $this->dimensions($variants);
        if ($prune) {
            // Option lists the OS no longer sends (e.g. "Type: Key / Gift" once Gift is its own product) go.
            $keep = [];
            foreach (array_keys($dims) as $name) {
                $keep[] = sanitize_title($name);
                $keep[] = wc_attribute_taxonomy_name(sanitize_title($name));
            }
            foreach ($attrs as $key => $attr) {
                if ($attr->get_variation() && !in_array($key, $keep, true) && !in_array(sanitize_title($attr->get_name()), $keep, true)) {
                    unset($attrs[$key]);
                }
            }
        }
        foreach ($dims as $name => $values) {
            $obj = $this->attribute_object($name, $values, $pos, true);
            $key = sanitize_title($obj->get_name());
            if (isset($attrs[$key])) {
                $old = $attrs[$key];
                $options = $prune ? $obj->get_options() : array_values(array_unique(array_merge($old->get_options(), $obj->get_options())));
                $old->set_options($options);
                $old->set_variation(true);
                $attrs[$key] = $old;
                if ($old->is_taxonomy()) {
                    // An option list changed in place is not seen as a change by WooCommerce: set the terms too.
                    wp_set_object_terms($parent->get_id(), array_map('intval', $options), $old->get_name());
                }
            } else {
                $pos++;
                $attrs[$key] = $obj;
            }
        }
        $parent->set_attributes($attrs);
    }

    /** A variation whose options (Platform, Edition, Region...) match, compared by slug. */
    private function variation_by_options($product_id, array $attrs)
    {
        if (!$attrs) {
            return 0;
        }
        $want = [];
        foreach ($attrs as $name => $value) {
            $want[sanitize_title((string) $name)] = sanitize_title((string) $value);
        }
        $parent = wc_get_product($product_id);
        foreach ($parent ? $parent->get_children() : [] as $child_id) {
            $child = wc_get_product($child_id);
            if (!$child) {
                continue;
            }
            $have = [];
            foreach ($child->get_attributes() as $key => $value) {
                $have[sanitize_title(preg_replace('/^(attribute_)?pa_/', '', (string) $key))] = sanitize_title((string) $value);
            }
            $ok = true;
            foreach ($want as $k => $val) {
                if (!isset($have[$k]) || $have[$k] !== $val) {
                    $ok = false;
                    break;
                }
            }
            if ($ok) {
                return (int) $child_id;
            }
        }
        return 0;
    }

    /** Price and stock only (used by price/stock synchronisation). */
    public function update_prices(array $items)
    {
        $results = [];
        $touched = [];
        foreach ($items as $item) {
            if (!is_array($item)) {
                continue;
            }
            $ext = sanitize_text_field($item['external_id'] ?? '');
            $vid = sanitize_text_field($item['variant_id'] ?? '');
            $parent = self::find_by_external($ext);
            if (!$parent) {
                $results[] = ['variant_id' => $vid, 'ok' => false, 'error' => 'product not mapped'];
                continue;
            }
            $target_id = WC_Product_Factory::get_product_type($parent) === 'variable' ? self::find_variation($parent, $vid) : $parent;
            $target = $target_id ? wc_get_product($target_id) : null;
            if (!$target) {
                $results[] = ['variant_id' => $vid, 'ok' => false, 'error' => 'variant not mapped'];
                continue;
            }
            $this->apply_price($target, $item);
            $target->save();
            $touched[$parent] = true;
            $results[] = ['variant_id' => $vid, 'ok' => true, 'product_id' => $target_id];
        }
        foreach (array_keys($touched) as $parent) {
            if (WC_Product_Factory::get_product_type($parent) === 'variable') {
                WC_Product_Variable::sync($parent);
            }
            wc_delete_product_transients($parent);
        }
        return ['ok' => true, 'results' => $results];
    }

    // ------------------------------------------------------------------ helpers

    private function apply_price($product, array $v)
    {
        $price = isset($v['regular_price']) && $v['regular_price'] !== null && $v['regular_price'] !== '' ? wc_format_decimal($v['regular_price']) : '';
        $in_stock = !empty($v['in_stock']) && $price !== '';
        $product->set_regular_price($price);
        // Storewide sale price and the lowest price a sale may reach after every discount (guaranteed-profit rules).
        if (array_key_exists('sale_price', $v)) {
            $sale = $v['sale_price'] !== null && $v['sale_price'] !== '' ? wc_format_decimal($v['sale_price']) : '';
            $product->set_sale_price($price !== '' && $sale !== '' && (float) $sale < (float) $price ? $sale : '');
            $product->set_date_on_sale_from(null);
            $product->set_date_on_sale_to(null);
        }
        if (array_key_exists('floor_price', $v)) {
            $floor = $v['floor_price'] !== null && $v['floor_price'] !== '' ? wc_format_decimal($v['floor_price']) : '';
            if ($floor === '') {
                $product->delete_meta_data('_omg_floor_price');
            } else {
                $product->update_meta_data('_omg_floor_price', $floor);
            }
        }
        $product->set_manage_stock(false);
        // Out of stock at every supplier: sold as a pre-order for 10% of the last price (connector 1.10).
        $pre = isset($v['preorder_price']) && $v['preorder_price'] !== null && $v['preorder_price'] !== '' ? wc_format_decimal($v['preorder_price']) : '';
        if (!$in_stock && $pre !== '' && (float) $pre > 0) {
            // Same regular + sale pair as when it was last in stock, so the storewide rules price it as before.
            $pre_sale = isset($v['preorder_sale_price']) && $v['preorder_sale_price'] !== null && $v['preorder_sale_price'] !== '' ? wc_format_decimal($v['preorder_sale_price']) : '';
            $product->set_regular_price($pre);
            $product->set_sale_price($pre_sale !== '' && (float) $pre_sale < (float) $pre ? $pre_sale : '');
            $product->update_meta_data('_omg_preorder', '1');
            $product->set_backorders('notify');
            $product->set_stock_status('onbackorder');
            return;
        }
        $product->delete_meta_data('_omg_preorder');
        $product->set_backorders('no');
        $product->set_stock_status($in_stock ? 'instock' : 'outofstock');
    }

    private function apply_sku($product, $sku)
    {
        $sku = wc_clean((string) $sku);
        if ($sku === '' || $product->get_sku() === $sku) {
            return;
        }
        try {
            $product->set_sku($sku);
        } catch (WC_Data_Exception $e) {
            $this->warnings[] = "SKU {$sku} is already used by another product; kept the existing SKU.";
        }
    }

    private function dimensions(array $variants)
    {
        $dims = [];
        foreach ($variants as $v) {
            foreach ((array) ($v['attributes'] ?? []) as $name => $value) {
                $name = wc_clean((string) $name);
                $value = wc_clean((string) $value);
                if ($name === '' || $value === '') {
                    continue;
                }
                $dims[$name][$value] = true;
            }
        }
        $out = [];
        foreach ($dims as $name => $values) {
            $out[$name] = array_keys($values);
        }
        return $out;
    }

    /** Use the store's global attribute (pa_*) when one exists with that name, otherwise a product-level one. */
    /** Store attribute slugs whose name differs from the OS field (OS "Publisher" → store "publishers"). */
    private const ATTRIBUTE_ALIASES = ['publisher' => 'publishers', 'developer' => 'developers', 'genre' => 'genres'];

    private function attribute_slug($name, $variation = false)
    {
        $slug = sanitize_title($name);
        // Only display attributes are aliased: option attributes keep their slug so existing variations still match.
        if (!$variation && isset(self::ATTRIBUTE_ALIASES[$slug]) && wc_attribute_taxonomy_id_by_name(self::ATTRIBUTE_ALIASES[$slug])) {
            return self::ATTRIBUTE_ALIASES[$slug];
        }
        return $slug;
    }

    private function attribute_object($name, array $values, $position, $variation, $visible = true)
    {
        $attr = new WC_Product_Attribute();
        $slug = $this->attribute_slug($name, $variation);
        $tax_id = wc_attribute_taxonomy_id_by_name($slug);
        if ($tax_id) {
            $taxonomy = wc_attribute_taxonomy_name($slug);
            $term_ids = [];
            foreach ($values as $value) {
                $term = term_exists($value, $taxonomy);
                if (!$term) {
                    $term = wp_insert_term($value, $taxonomy);
                }
                if (!is_wp_error($term)) {
                    $term_ids[] = (int) (is_array($term) ? $term['term_id'] : $term);
                }
            }
            $attr->set_id($tax_id);
            $attr->set_name($taxonomy);
            $attr->set_options($term_ids);
        } else {
            $attr->set_id(0);
            $attr->set_name($name);
            $attr->set_options(array_values($values));
        }
        $attr->set_position($position);
        $attr->set_visible($visible);
        $attr->set_variation($variation);
        return $attr;
    }

    private function attributes(array $display, array $dims, $variable)
    {
        $out = [];
        $pos = 0;
        foreach ($dims as $name => $values) {
            $obj = $this->attribute_object($name, $values, $pos++, (bool) $variable);
            $out[$obj->get_name()] = $obj;
        }
        foreach ($display as $a) {
            if (!is_array($a) || empty($a['name']) || empty($a['options'])) {
                continue;
            }
            $name = wc_clean((string) $a['name']);
            if (isset($dims[$name])) {
                continue;
            }
            $obj = $this->attribute_object($name, array_map('wc_clean', (array) $a['options']), $pos++, false, !isset($a['visible']) || $a['visible']);
            $out[$obj->get_name()] = $obj;
        }
        return $out;
    }

    private function variation_attributes(array $v)
    {
        $out = [];
        foreach ((array) ($v['attributes'] ?? []) as $name => $value) {
            $name = wc_clean((string) $name);
            $value = wc_clean((string) $value);
            if ($name === '' || $value === '') {
                continue;
            }
            $slug = sanitize_title($name);
            if (wc_attribute_taxonomy_id_by_name($slug)) {
                $taxonomy = wc_attribute_taxonomy_name($slug);
                $term = get_term_by('name', $value, $taxonomy);
                $out[$taxonomy] = $term ? $term->slug : sanitize_title($value);
            } else {
                $out[$slug] = $value;
            }
        }
        return $out;
    }

    private function sync_variations($parent_id, array $variants, array $dims)
    {
        $ids = [];
        $keep = [];
        foreach ($variants as $i => $v) {
            $vid = sanitize_text_field($v['variant_id'] ?? '');
            if ($vid === '') {
                continue;
            }
            $existing = self::find_variation($parent_id, $vid);
            $variation = $existing ? wc_get_product($existing) : new WC_Product_Variation();
            if (!$existing) {
                $variation->set_parent_id($parent_id);
                $variation->set_virtual(true);
            }
            $variation->set_attributes($this->variation_attributes($v));
            $variation->set_status('publish');
            $variation->set_menu_order($i);
            $this->apply_sku($variation, $v['sku'] ?? '');
            $this->apply_price($variation, $v);
            $variation_id = $variation->save();
            update_post_meta($variation_id, '_omg_variant_id', $vid);
            $ids[$vid] = $variation_id;
            $keep[] = $variation_id;
        }
        // Variations OMGGamer OS no longer sends are hidden, not deleted (orders may reference them).
        $parent = wc_get_product($parent_id);
        foreach ($parent ? $parent->get_children() : [] as $child_id) {
            if (!in_array($child_id, $keep, true) && get_post_meta($child_id, '_omg_variant_id', true) !== '') {
                $child = wc_get_product($child_id);
                if ($child && $child->get_status() !== 'private') {
                    $child->set_status('private');
                    $child->save();
                }
            }
        }
        return $ids;
    }

    private function category_ids(array $paths)
    {
        $ids = [];
        foreach ($paths as $path) {
            $parent = 0;
            foreach ((array) $path as $name) {
                $name = wc_clean((string) $name);
                if ($name === '') {
                    continue;
                }
                $term = term_exists($name, 'product_cat', $parent);
                if (!$term) {
                    $term = wp_insert_term($name, 'product_cat', ['parent' => $parent]);
                }
                if (is_wp_error($term)) {
                    $this->warnings[] = "Category {$name}: " . $term->get_error_message();
                    break;
                }
                $parent = (int) (is_array($term) ? $term['term_id'] : $term);
            }
            if ($parent) {
                $ids[] = $parent;
            }
        }
        return array_values(array_unique($ids));
    }

    private function tag_ids(array $tags)
    {
        $ids = [];
        foreach (array_slice($tags, 0, 20) as $tag) {
            $tag = wc_clean((string) $tag);
            if ($tag === '') {
                continue;
            }
            $term = term_exists($tag, 'product_tag');
            if (!$term) {
                $term = wp_insert_term($tag, 'product_tag');
            }
            if (!is_wp_error($term)) {
                $ids[] = (int) (is_array($term) ? $term['term_id'] : $term);
            }
        }
        return $ids;
    }

    private function find_attachment($url)
    {
        global $wpdb;
        $id = $wpdb->get_var($wpdb->prepare(
            "SELECT post_id FROM {$wpdb->postmeta} WHERE meta_key = '_omg_source_url' AND meta_value = %s LIMIT 1",
            $url
        ));
        return $id ? (int) $id : 0;
    }

    /** Download each image once (remembered by source URL), set alt text, featured image and gallery. */
    private function sync_images($product_id, array $images)
    {
        if (!$images) {
            return;
        }
        require_once ABSPATH . 'wp-admin/includes/file.php';
        require_once ABSPATH . 'wp-admin/includes/media.php';
        require_once ABSPATH . 'wp-admin/includes/image.php';
        $ids = [];
        foreach (array_slice($images, 0, 8) as $img) {
            $url = esc_url_raw(is_array($img) ? ($img['url'] ?? '') : (string) $img);
            if (!$url || !preg_match('#^https://#i', $url)) {
                continue;
            }
            // The supplier's image is the key (the URL may be a temporary renamed copy on OMGGamer OS).
            $source = esc_url_raw(is_array($img) ? ($img['source'] ?? '') : '') ?: $url;
            $att = $this->find_attachment($source) ?: ($source !== $url ? $this->find_attachment($url) : 0);
            if (!$att) {
                $tmp = download_url($url, 30);
                if (is_wp_error($tmp)) {
                    $this->warnings[] = "Image not downloaded ({$url}): " . $tmp->get_error_message();
                    continue;
                }
                // SEO file name from OMGGamer OS ("game-title-steam-key-cover.jpg"); the supplier's name otherwise.
                $seo = is_array($img) ? sanitize_file_name((string) ($img['filename'] ?? '')) : '';
                $name = $seo ?: (basename(parse_url($url, PHP_URL_PATH)) ?: 'image.jpg');
                if (!preg_match('/\.(jpe?g|png|gif|webp)$/i', $name)) {
                    $name .= '.jpg';
                }
                $att = media_handle_sideload(['name' => $name, 'tmp_name' => $tmp], $product_id);
                if (is_wp_error($att)) {
                    @unlink($tmp);
                    $this->warnings[] = "Image not saved ({$url}): " . $att->get_error_message();
                    continue;
                }
                update_post_meta($att, '_omg_source_url', $source);
            }
            if (is_array($img) && !empty($img['alt'])) {
                update_post_meta($att, '_wp_attachment_image_alt', sanitize_text_field($img['alt']));
            }
            // Media library title (also used as the image title attribute) describes the product, not the file.
            if (is_array($img) && !empty($img['title'])) {
                $t = sanitize_text_field($img['title']);
                if (get_the_title($att) !== $t) {
                    wp_update_post(['ID' => (int) $att, 'post_title' => $t]);
                }
            }
            $ids[] = (int) $att;
        }
        if ($ids) {
            $product = wc_get_product($product_id);
            $product->set_image_id($ids[0]);
            $product->set_gallery_image_ids(array_slice($ids, 1));
            $product->save();
        }
    }

    /**
     * Store page sections written in OMGGamer OS AI Studio, in the meta keys the product page and its editor read.
     * Only these keys are accepted; an empty value removes that section.
     */
    private const CONTENT_META = [
        'omg_whats_included' => 'html',
        'omg_activation_steps' => 'html',
        'omg_system_requirements' => 'html',
        'omg_region_warning' => 'text',
        'omg_delivery_note' => 'text',
        'omg_pills' => 'text',
        'omg_metacritic' => 'number',
        'omg_faq' => 'faq',
    ];

    private function content_meta($product_id, array $meta)
    {
        foreach (self::CONTENT_META as $key => $kind) {
            if (!array_key_exists($key, $meta)) {
                continue;
            }
            $raw = is_scalar($meta[$key]) ? (string) $meta[$key] : '';
            if ($kind === 'html') {
                $val = trim(wp_kses_post($raw));
            } elseif ($kind === 'faq') {
                // JSON list of {q, a}: plain text only, at most 10 items.
                $items = [];
                foreach ((array) json_decode($raw, true) as $row) {
                    $q = is_array($row) ? sanitize_text_field((string) ($row['q'] ?? '')) : '';
                    $a = is_array($row) ? sanitize_textarea_field((string) ($row['a'] ?? '')) : '';
                    if ($q !== '' && $a !== '') {
                        $items[] = ['q' => $q, 'a' => $a];
                    }
                }
                $val = $items ? wp_json_encode(array_slice($items, 0, 10)) : '';
            } elseif ($kind === 'number') {
                $val = preg_match('/^\d{1,3}$/', trim($raw)) ? trim($raw) : '';
            } else {
                $val = sanitize_text_field($raw);
            }
            if ($val === '') {
                delete_post_meta($product_id, $key);
            } else {
                update_post_meta($product_id, $key, $val);
            }
        }
    }

    private function seo($product_id, array $seo)
    {
        $title = isset($seo['title']) ? sanitize_text_field($seo['title']) : '';
        $desc = isset($seo['description']) ? sanitize_text_field($seo['description']) : '';
        $keyword = isset($seo['focus_keyword']) ? sanitize_text_field($seo['focus_keyword']) : '';
        if ($keyword !== '') {
            if (class_exists('RankMath')) {
                update_post_meta($product_id, 'rank_math_focus_keyword', $keyword);
            }
            if (defined('WPSEO_VERSION')) {
                update_post_meta($product_id, '_yoast_wpseo_focuskw', $keyword);
            }
            update_post_meta($product_id, '_omg_seo_focus_keyword', $keyword);
        }
        if ($title === '' && $desc === '') {
            return;
        }
        if (defined('WPSEO_VERSION')) {
            if ($title !== '') update_post_meta($product_id, '_yoast_wpseo_title', $title);
            if ($desc !== '') update_post_meta($product_id, '_yoast_wpseo_metadesc', $desc);
        }
        if (class_exists('RankMath')) {
            if ($title !== '') update_post_meta($product_id, 'rank_math_title', $title);
            if ($desc !== '') update_post_meta($product_id, 'rank_math_description', $desc);
        }
        update_post_meta($product_id, '_omg_seo_title', $title);
        update_post_meta($product_id, '_omg_seo_description', $desc);
    }

    /** New products belong to the configured vendor (Dokan) or the first administrator. */
    private function assign_author($product_id)
    {
        $author = (int) get_option('omg_connector_vendor_id', 0);
        if (!$author || !get_userdata($author)) {
            $admins = get_users(['role' => 'administrator', 'number' => 1, 'orderby' => 'ID', 'fields' => 'ID']);
            $author = $admins ? (int) $admins[0] : 0;
        }
        if ($author) {
            wp_update_post(['ID' => $product_id, 'post_author' => $author]);
        }
    }
}
