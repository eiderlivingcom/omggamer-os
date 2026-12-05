<?php
/**
 * One-off (wp eval-file): let the store send from two addresses on the same SMTP connection (orders@ for orders,
 * support@ for accounts), then build the new emails for real orders WITHOUT sending them. Prints no credentials.
 */
$s = get_option('fluentmail-settings', []);
$orders = 'orders@omggamer.email';
$support = 'support@omggamer.email';
$key = $s['mappings'][$orders] ?? null;
if (!$key || empty($s['connections'][$key])) {
    echo "NO CONNECTION for $orders: nothing changed\n";
} else {
    $before = $s['connections'][$key]['provider_settings']['force_from_email'] ?? '';
    $s['connections'][$key]['provider_settings']['force_from_email'] = 'no';
    $s['mappings'][$support] = $key;
    update_option('fluentmail-settings', $s);
    echo "SMTP: force_from_email $before -> no, $support mapped to the same connection\n";
}
update_option('woocommerce_email_from_address', $orders);

$mailer = WC()->mailer();
$shown = [];
foreach (wc_get_orders(['limit' => 12, 'orderby' => 'date', 'order' => 'DESC', 'type' => 'shop_order']) as $order) {
    $class = ['completed' => 'WC_Email_Customer_Completed_Order', 'processing' => 'WC_Email_Customer_Processing_Order', 'refunded' => 'WC_Email_Customer_Refunded_Order', 'failed' => 'WC_Email_Customer_Failed_Order'][$order->get_status()] ?? null;
    if (!$class || isset($shown[$class]) || empty($mailer->emails[$class])) {
        continue;
    }
    $shown[$class] = true;
    $email = $mailer->emails[$class];
    $email->object = $order;
    $out = OMG_Emails::woo(['nobody@example.invalid', 'STANDARD', '<p>standard</p>', 'Content-Type: text/html', []], $email);
    $new = $out[1] !== 'STANDARD';
    printf("DRY #%s %s -> %s | from=%s | leftover=%d | %d bytes\n", $order->get_order_number(), $order->get_status(), $new ? $out[1] : 'standard email', apply_filters('wp_mail_from', 'x'), substr_count($out[2], '{{') + substr_count($out[2], '__EMPTY__'), strlen($out[2]));
    do_action('wp_mail_succeeded', []);
}
$r = OMG_Emails::render('welcome', ['customer_name' => 'Test', 'account_email' => 'test@example.invalid', 'event_date' => 'today', 'set_password_url' => '']);
echo 'welcome renders: ', $r ? 'yes' : 'NO', "\nlogo: ", wp_remote_retrieve_response_code(wp_remote_head(content_url('uploads/omg-brand/email-logo.png'))), "\n";
