<?php
/**
 * Exchange rates: the European Central Bank's public daily reference rates (EUR base),
 * https://www.ecb.europa.eu/stats/eurofxref/eurofxref-daily.xml, published on working days around 16:00 CET.
 * The last good set is kept if a fetch fails; nothing is guessed.
 *
 * Currencies the ECB does not publish come from fixed official pegs (Gulf currencies to the dollar, the
 * Bosnian mark to the euro) or, for the few that float, from the public domain (CC0) daily set at
 * https://github.com/fawazahmed0/exchange-api.
 */

if (!defined('ABSPATH')) {
    exit;
}

final class OMG_Markets_Rates
{
    public const OPTION = 'omg_markets_rates';
    public const CRON = 'omg_markets_refresh_rates';
    public const URL = 'https://www.ecb.europa.eu/stats/eurofxref/eurofxref-daily.xml';

    public const EXTRA_URL = 'https://cdn.jsdelivr.net/npm/@fawazahmed0/currency-api@latest/v1/currencies/eur.json';

    /** Fixed official rates: units per 1 US dollar. */
    private const USD_PEGS = ['AED' => 3.6725, 'SAR' => 3.75, 'QAR' => 3.64, 'BHD' => 0.376, 'OMR' => 0.3845];

    /** The Bosnian convertible mark's currency board: units per 1 euro. */
    private const BAM_PER_EUR = 1.95583;

    /** Floating currencies the ECB does not publish. */
    private const EXTRA = ['KWD', 'UAH', 'RSD', 'ALL', 'MKD', 'MDL'];

    private static ?array $data = null;

    public static function init(): void
    {
        add_action(self::CRON, [__CLASS__, 'refresh']);
        if (!wp_next_scheduled(self::CRON)) {
            self::schedule();
        }
    }

    public static function schedule(): void
    {
        wp_clear_scheduled_hook(self::CRON);
        wp_schedule_event(time() + 300, 'twicedaily', self::CRON);
    }

    /** ['date' => 'Y-m-d', 'fetched' => unix, 'rates' => ['USD' => 1.08, ...], 'error' => ''] */
    public static function data(): array
    {
        if (self::$data === null) {
            $d = get_option(self::OPTION, []);
            self::$data = is_array($d) ? $d : [];
        }
        return self::$data;
    }

    /** Currencies the ECB publishes, plus EUR. */
    public static function currencies(): array
    {
        $c = array_keys(self::table());
        $c[] = 'EUR';
        sort($c);
        return array_values(array_unique($c));
    }

    /** How many units of $to one unit of $from buys, or null if either is not published. */
    public static function rate(string $from, string $to): ?float
    {
        if ($from === $to) {
            return 1.0;
        }
        $r = self::table();
        if (empty($r[$from]) || empty($r[$to])) {
            return null;
        }
        return (float) $r[$to] / (float) $r[$from];
    }

    /** Every known rate, as units per 1 euro. */
    private static function table(): array
    {
        $r = (self::data()['rates'] ?? []) + (self::data()['extra'] ?? []);
        $r['EUR'] = 1.0;
        $r += ['BAM' => self::BAM_PER_EUR];
        if (!empty($r['USD'])) {
            foreach (self::USD_PEGS as $cur => $per_usd) {
                $r += [$cur => $per_usd * (float) $r['USD']];
            }
        }
        return $r;
    }

    /**
     * The floating currencies the ECB leaves out. A rate that jumps by more than a fifth from the last good one
     * is taken as a bad figure and the old one is kept; so is everything when the fetch fails.
     */
    private static function extra(array $previous): array
    {
        $res = wp_remote_get(self::EXTRA_URL, ['timeout' => 20, 'user-agent' => 'OMGGamer-Markets/' . OMG_MARKETS_VERSION]);
        if (is_wp_error($res) || (int) wp_remote_retrieve_response_code($res) !== 200) {
            return $previous;
        }
        $all = json_decode((string) wp_remote_retrieve_body($res), true)['eur'] ?? [];
        foreach (self::EXTRA as $cur) {
            $rate = (float) ($all[strtolower($cur)] ?? 0);
            $old = (float) ($previous[$cur] ?? 0);
            if ($rate > 0 && ($old <= 0 || abs($rate / $old - 1) < 0.2)) {
                $previous[$cur] = $rate;
            }
        }
        return $previous;
    }

    /** @return true|string true on success, otherwise the reason it failed. */
    public static function refresh()
    {
        $res = wp_remote_get(self::URL, ['timeout' => 20, 'user-agent' => 'OMGGamer-Markets/' . OMG_MARKETS_VERSION]);
        $error = '';
        $rates = [];
        $date = '';
        if (is_wp_error($res)) {
            $error = $res->get_error_message();
        } elseif ((int) wp_remote_retrieve_response_code($res) !== 200) {
            $error = 'ECB answered HTTP ' . wp_remote_retrieve_response_code($res);
        } else {
            $prev = libxml_use_internal_errors(true);
            $xml = simplexml_load_string(wp_remote_retrieve_body($res), 'SimpleXMLElement', LIBXML_NONET);
            libxml_use_internal_errors($prev);
            if (!$xml) {
                $error = 'The ECB response was not valid XML';
            } else {
                foreach ($xml->xpath('//*[@currency and @rate]') ?: [] as $el) {
                    $cur = strtoupper((string) $el['currency']);
                    $rate = (float) $el['rate'];
                    if (strlen($cur) === 3 && $rate > 0) {
                        $rates[$cur] = $rate;
                    }
                }
                $t = $xml->xpath('//*[@time]');
                $date = $t ? (string) $t[0]['time'] : '';
                if (!$rates) {
                    $error = 'The ECB response contained no rates';
                }
            }
        }
        $data = self::data();
        $extra = self::extra($data['extra'] ?? []);
        if ($error) {
            $data['error'] = $error;
            $data['failed'] = time();
        } else {
            $data = ['date' => $date, 'fetched' => time(), 'rates' => $rates, 'error' => ''];
        }
        $data['extra'] = $extra;
        update_option(self::OPTION, $data, true);
        self::$data = $data;
        if (!$error) {
            do_action('omg_markets_rates_updated');
        }
        return $error ?: true;
    }
}
