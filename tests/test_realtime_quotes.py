from __future__ import annotations

import unittest

from src.realtime_quotes import parse_tencent_quote_payload, tencent_symbol


class RealtimeQuoteTests(unittest.TestCase):
    def test_tencent_symbol_uses_market_or_code_prefix(self) -> None:
        self.assertEqual(tencent_symbol("688331", "sh"), "sh688331")
        self.assertEqual(tencent_symbol("000001", "sz"), "sz000001")
        self.assertEqual(tencent_symbol("688331"), "sh688331")
        self.assertEqual(tencent_symbol("300750"), "sz300750")
        self.assertIsNone(tencent_symbol("430001"))

    def test_parse_tencent_quote_payload(self) -> None:
        payload = (
            'v_sh688331="1~荣昌生物~688331~133.00~143.01~140.00~11123379~5183898~'
            '5939481~132.80~4~132.79~2~132.78~1~132.76~10~132.75~23~133.00~18~'
            '133.03~2~133.05~6~133.06~7~133.07~45~~20260707120540~-10.01~'
            '-7.00~142.66~131.05~133.00/11123379/1504569958~11123379~150457~'
            '3.13~58.12";'
        )
        parsed = parse_tencent_quote_payload(payload)
        self.assertEqual(len(parsed), 1)
        row = parsed.iloc[0]
        self.assertEqual(row["code"], "688331")
        self.assertEqual(row["market"], "sh")
        self.assertEqual(row["name"], "荣昌生物")
        self.assertEqual(row["realtime_price"], 133.00)
        self.assertEqual(row["realtime_change_pct"], -7.00)
        self.assertEqual(row["realtime_volume"], 111233.79)
        self.assertEqual(row["realtime_amount"], 1504569958)
        self.assertEqual(row["realtime_snapshot_at"].strftime("%Y-%m-%d %H:%M:%S"), "2026-07-07 12:05:40")

    def test_parse_tencent_quote_payload_keeps_volume_lots_when_already_lots(self) -> None:
        payload = (
            'v_sh603259="1~药明康德~603259~125.99~120.24~118.88~590527~269893~'
            '236172~125.98~3~125.97~12~125.96~7~125.95~20~125.94~11~125.99~5~'
            '126.00~45~126.01~12~126.02~1~126.03~2~~20260714143000~5.75~'
            '4.78~126.18~117.92~125.99/590527/7288052317~590527~728805~'
            '2.39~18.49";'
        )
        parsed = parse_tencent_quote_payload(payload)
        self.assertEqual(len(parsed), 1)
        row = parsed.iloc[0]
        self.assertEqual(row["code"], "603259")
        self.assertEqual(row["realtime_volume"], 590527)
        self.assertEqual(row["realtime_amount"], 7288052317)


if __name__ == "__main__":
    unittest.main()
