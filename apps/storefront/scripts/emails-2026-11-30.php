<?php
/**
 * One-off (wp eval-file): store contact addresses by role.
 *   support@omggamer.email  everything support / default
 *   partner@omggamer.com    partnerships and advertising
 *   affiliate@omggamer.email affiliates
 *   hello@omggamer.com      general
 *   legal@omggamer.com      legal notices
 * Customer emails, account-linked settings (PayPal, admin, mail sender) and revisions are not touched.
 * Everything changed is backed up to $HOME/omg-emails-backup-<time>.json first. Pass "apply" to write.
 */

$apply = in_array('apply', $args ?? [], true);
$backup = [];
$log = [];

/** str_replace inside any (possibly nested) value. */
$deep = static function ($v, array $pairs) use (&$deep) {
    if (is_array($v)) {
        foreach ($v as $k => $x) {
            $v[$k] = $deep($x, $pairs);
        }
        return $v;
    }
    return is_string($v) ? strtr($v, $pairs) : $v;
};

// Store (site 1): footer template "Email … Support replies in about 4 minutes" is a support line.
$jobs = [
    1 => [
        100 => ['hello@omggamer.com' => 'support@omggamer.email'],
    ],
    // Blog (site 2).
    2 => [
        83 => ['roger@omggamer.com' => 'partner@omggamer.com'],             // Advertising Policy
        87 => ['hello@omggamer.com' => 'legal@omggamer.com'],               // Terms: Notice of Dispute
        88 => ['refund@omggamer.com' => 'support@omggamer.email'],          // Refund Policy
        89 => [                                                              // Contact Us
            '<br>support@omggamer.com' => '<br>support@omggamer.email<br>Partnerships: partner@omggamer.com<br>Affiliates: affiliate@omggamer.email<br>Legal: legal@omggamer.com',
            'support@omggamer.com' => 'support@omggamer.email',
        ],
        120 => ['hello@omggamer.com' => 'partner@omggamer.com'],            // Media Kit
        128 => ['editorial@omggamer.com' => 'support@omggamer.email'],      // Fact Checking Policy
        1202 => ['roger@omggamer.com' => 'support@omggamer.email'],         // blog post
        2175 => ['roger@omggamer.com' => 'support@omggamer.email'],         // blog post
    ],
];

foreach ($jobs as $blog => $posts) {
    switch_to_blog($blog);
    foreach ($posts as $id => $pairs) {
        $post = get_post($id);
        if (!$post) {
            $log[] = "blog$blog #$id missing";
            continue;
        }
        $content = (string) $post->post_content;
        $new = strtr($content, $pairs);
        if ($new !== $content) {
            $backup["$blog:$id:post_content"] = $content;
            $log[] = "blog$blog #$id {$post->post_title}: content changed";
            if ($apply) {
                wp_update_post(['ID' => $id, 'post_content' => wp_slash($new)]);
            }
        }
        foreach (get_post_meta($id) as $key => $values) {
            if (strpos((string) $key, '_edit') === 0) {
                continue;
            }
            foreach ($values as $raw) {
                $val = maybe_unserialize($raw);
                if (is_string($val) && ($j = json_decode($val, true)) !== null && is_array($j)) {
                    $changed = $deep($j, $pairs);
                    if ($changed !== $j) {
                        $backup["$blog:$id:$key"] = $raw;
                        $log[] = "blog$blog #$id meta $key (json) changed";
                        if ($apply) {
                            update_post_meta($id, $key, wp_slash(wp_json_encode($changed)));
                        }
                    }
                    continue;
                }
                $changed = $deep($val, $pairs);
                if ($changed !== $val) {
                    $backup["$blog:$id:$key"] = $raw;
                    $log[] = "blog$blog #$id meta $key changed";
                    if ($apply) {
                        update_post_meta($id, $key, $changed);
                    }
                }
            }
        }
        clean_post_cache($id);
    }
    restore_current_blog();
}

$file = getenv('HOME') . '/omg-emails-backup-' . gmdate('YmdHis') . '.json';
if ($apply) {
    file_put_contents($file, wp_json_encode($backup));
    chmod($file, 0600);
}
echo ($apply ? "APPLIED (backup $file)\n" : "DRY RUN\n") . implode("\n", $log) . "\n";
