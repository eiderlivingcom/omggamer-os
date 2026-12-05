<?php
/**
 * One-off (wp eval-file <this> <recipient> [template id]): the order mailbox is order@omggamer.email. Point the SMTP connection and
 * WooCommerce at it, then send two test emails with sample data (no customer's data) to <recipient>.
 */
$to = (string) ($args[0] ?? '');
if (!is_email($to)) {
    exit("no recipient\n");
}
$order = 'order@omggamer.email';
$s = get_option('fluentmail-settings', []);
$key = $s['mappings'][$order] ?? ($s['mappings']['orders@omggamer.email'] ?? null);
if (!$key || empty($s['connections'][$key])) {
    exit("no SMTP connection: nothing changed\n");
}
$s['mappings'][$order] = $key;
$s['connections'][$key]['provider_settings']['sender_email'] = $order;
update_option('fluentmail-settings', $s);
update_option('woocommerce_email_from_address', $order);

$failed = '';
add_action('wp_mail_failed', static function ($e) use (&$failed) { $failed = $e->get_error_message(); });

$mails = [
    'order-completed' => [
        ['customer_name' => 'Tester', 'order_number' => 'TEST-1001', 'order_date' => wp_date('j F Y, H:i'), 'event_date' => wp_date('j F Y, H:i'), 'payment_method' => 'Test (no payment)', 'billing_email' => $to, 'total' => '$27.00', 'item_platform' => 'Xbox One', 'item_region' => 'Global', 'activation_guide_url' => home_url('/account/keys/')],
        [['item_name' => 'Sample game (test email, not a real order)', 'item_qty' => '1', 'item_total' => '$30.00', 'item_image' => '', 'item_platform' => 'Xbox One', 'item_region' => 'Global', 'item_type' => 'Digital key']],
        [['Subtotal', '$30.00'], ['Discount', '-$3.00'], ['Total', '$27.00']],
    ],
    'welcome' => [['customer_name' => 'Tester', 'account_email' => $to, 'event_date' => wp_date('j F Y, H:i'), 'set_password_url' => ''], [], []],
];
if (!empty($args[1])) {
    $mails = array_intersect_key($mails, [$args[1] => 1]);
}
foreach ($mails as $id => $m) {
    $r = OMG_Emails::render($id, ...$m);
    if (!$r) {
        echo "$id: could not be built\n";
        continue;
    }
    $support = json_decode(file_get_contents(WPMU_PLUGIN_DIR . '/omg-emails/meta.json'), true)['mails'][$id]['from'] === 'support';
    $from = $support ? 'support@omggamer.email' : $order;
    $set = static fn () => $from;
    add_filter('wp_mail_from', $set, 10000);
    $failed = '';
    $ok = wp_mail($to, '[TEST] ' . $r[0], $r[1], ['Content-Type: text/html; charset=UTF-8', 'Reply-To: OMGGamer Support <support@omggamer.email>']);
    remove_filter('wp_mail_from', $set, 10000);
    echo "$id from $from: ", $ok && !$failed ? 'accepted by the mail server' : "FAILED $failed", "\n";
}
global $wpdb;
foreach ($wpdb->get_results("SELECT `from`, subject, status, created_at FROM {$wpdb->prefix}fsmpt_email_logs ORDER BY id DESC LIMIT 4") as $row) {
    echo "log: {$row->created_at} | {$row->status} | {$row->from} | {$row->subject}\n";
}
