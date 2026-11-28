<?php
/**
 * Sample order + PRO membership on one account, to see how the account pages look.
 *
 *   wp eval-file sample-account.php <login> setup     adds a sample game order (with a sample key) and an active PRO membership
 *   wp eval-file sample-account.php <login> cleanup   removes them again
 *
 * Nothing is charged and nothing is bought: the order is set to "completed" directly (never "processing" /
 * paid, so it is not sent to OMGGamer OS), the membership renews manually (no card on file, no automatic
 * charge), and order emails are switched off while the script runs. Everything is tagged _omg_sample.
 */

$login = $args[0] ?? '';
$cmd   = $args[1] ?? 'setup';
$user  = $login ? get_user_by( 'login', $login ) : null;
if ( ! $user ) {
	WP_CLI::error( 'User not found: ' . $login );
}
$uid = $user->ID;
$pro = class_exists( 'OMG_Pro_Offer' ) ? OMG_Pro_Offer::PRODUCT : 1906;

foreach ( array( 'new_order', 'customer_completed_order', 'customer_processing_order', 'customer_new_account', 'new_renewal_order', 'customer_renewal_invoice', 'customer_completed_renewal_order' ) as $e ) {
	add_filter( 'woocommerce_email_enabled_' . $e, '__return_false' );
}

if ( 'cleanup' === $cmd ) {
	$n = 0;
	foreach ( array( 'shop_subscription', 'shop_order' ) as $type ) {
		foreach ( wc_get_orders( array( 'customer_id' => $uid, 'type' => $type, 'limit' => -1, 'status' => 'any', 'meta_key' => '_omg_sample', 'meta_value' => '1' ) ) as $o ) {
			$o->delete( true );
			++$n;
		}
	}
	WP_CLI::success( "Removed $n sample order(s) / membership(s)." );
	return;
}

// A real store product with a picture, digital (not hardware), so the page shows a real image and name.
$product = null;
foreach ( get_posts( array( 'post_type' => 'product', 'post_status' => 'publish', 'numberposts' => 60, 'fields' => 'ids', 'orderby' => 'rand' ) ) as $id ) {
	if ( $id === $pro || ( class_exists( 'OMG_SEO' ) && OMG_SEO::physical( $id ) ) ) {
		continue;
	}
	$p = wc_get_product( $id );
	if ( $p && $p->get_image_id() ) {
		$product = $p->is_type( 'variable' ) ? ( wc_get_product( $p->get_children()[0] ?? 0 ) ?: $p ) : $p;
		break;
	}
}
if ( ! $product ) {
	WP_CLI::error( 'No product found.' );
}

$order = wc_create_order( array( 'customer_id' => $uid, 'status' => 'pending', 'created_via' => 'omg-sample' ) );
$item  = $order->add_product( $product, 1 );
wc_update_order_item_meta( $item, '_omg_keys', array( array( 'type' => 'text/plain', 'serial' => 'SAMPL-E7KEY-9QX2M-4TZ8P' ) ) );
$pro_item = $order->add_product( wc_get_product( $pro ), 1, array( 'subtotal' => 0.99, 'total' => 0.99 ) );
foreach ( array( 'first_name', 'last_name', 'email', 'country' ) as $f ) {
	$v = get_user_meta( $uid, 'billing_' . $f, true );
	if ( 'email' === $f && ! $v ) {
		$v = $user->user_email;
	}
	if ( $v ) {
		$order->{'set_billing_' . $f}( $v );
	}
}
$order->set_payment_method( 'stripe' );
$order->set_payment_method_title( 'Credit / Debit Card' );
$order->set_transaction_id( 'sample-' . wp_generate_password( 10, false ) );
$order->update_meta_data( '_omg_sample', '1' );
$order->calculate_totals();
$order->save();
$order->update_status( 'completed', 'Sample order to preview the account pages (not a real order, nothing charged).' );

$made = 'order #' . $order->get_order_number();
if ( function_exists( 'wcs_create_subscription' ) ) {
	$sub = wcs_create_subscription( array( 'order_id' => $order->get_id(), 'customer_id' => $uid, 'billing_period' => 'month', 'billing_interval' => 1, 'start_date' => gmdate( 'Y-m-d H:i:s' ), 'status' => 'pending' ) );
	if ( is_wp_error( $sub ) ) {
		WP_CLI::warning( 'Membership not created: ' . $sub->get_error_message() );
	} else {
		$sub->add_product( wc_get_product( $pro ), 1, array( 'subtotal' => 6.99, 'total' => 6.99 ) );
		$sub->set_billing_email( $order->get_billing_email() );
		$sub->set_requires_manual_renewal( true );
		$sub->update_meta_data( '_omg_sample', '1' );
		$sub->calculate_totals();
		$sub->update_dates( array( 'next_payment' => gmdate( 'Y-m-d H:i:s', strtotime( '+1 month' ) ) ) );
		$sub->save();
		$sub->update_status( 'active', 'Sample PRO membership to preview the account pages (manual renewal, never charged automatically).' );
		$made .= ', PRO membership #' . $sub->get_id();
	}
}
WP_CLI::success( 'Added ' . $made . ' for ' . $login . ' (customer ID ' . get_user_meta( $uid, 'omg_customer_id', true ) . ').' );
