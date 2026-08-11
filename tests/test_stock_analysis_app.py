from __future__ import annotations

import time
import unittest
from pathlib import Path
from unittest.mock import patch

import pandas as pd

from stock_analysis_app import app


class StockAnalysisAppDataStoreTest(unittest.TestCase):
    def test_sparkline_prices_returns_last_60_chronological_closes(self) -> None:
        store = app.DataStore()
        dates = pd.date_range("2026-01-01", periods=61, freq="D")
        factors = pd.DataFrame(
            {
                "code": ["000001"] * 61 + ["000002"],
                "date": list(dates) + [dates[-1]],
                "qfq_close": list(range(1, 62)) + [12.5],
            }
        )

        with patch.object(store, "_sparkline_factors", return_value=factors):
            result = store.sparkline_prices(["1", "000002"], limit=60)

        self.assertEqual(len(result["000001"]), 60)
        self.assertEqual(result["000001"][0], 2.0)
        self.assertEqual(result["000001"][-1], 61.0)
        self.assertNotIn("000002", result)

    def test_signals_adds_sparkline_to_stock_pools_but_not_all_market(self) -> None:
        store = app.DataStore()
        latest = pd.DataFrame(
            [
                {
                    "code": "000001",
                    "name": "测试股票",
                    "date": pd.Timestamp("2026-07-17").date(),
                    "qfq_close": 10.0,
                    "change_pct": 1.0,
                    "signal_score": 90.0,
                    "final_signal": True,
                }
            ]
        )

        with (
            patch.object(store, "latest_signals", return_value=latest.copy()),
            patch.object(store, "profiles", return_value=pd.DataFrame()),
            patch.object(store, "_merge_realtime_quotes", side_effect=lambda frame: (frame, {})),
            patch.object(store, "sparkline_prices", return_value={"000001": [9.0, 10.0]}) as sparkline_prices,
            patch.object(store, "mini_ohlc_bars", return_value={"000001": [{"date": "2026-07-17"}]}) as mini_ohlc_bars,
        ):
            stock_pool = store.signals({"watchlist": ["final"]})
            all_market = store.signals({"watchlist": ["all"], "include_sparkline": ["1"]})

        self.assertEqual(stock_pool["rows"][0]["sparkline_60"], [9.0, 10.0])
        self.assertNotIn("sparkline_60", all_market["rows"][0])
        self.assertNotIn("mini_ohlc", all_market["rows"][0])
        sparkline_prices.assert_called_once()
        mini_ohlc_bars.assert_not_called()

    def test_signals_return_latest_true_range_adr_fields_for_final_and_all_market(self) -> None:
        store = app.DataStore()
        latest = pd.DataFrame(
            [
                {
                    "code": "000001",
                    "name": "Alpha",
                    "date": pd.Timestamp("2026-07-17").date(),
                    "qfq_close": 10.0,
                    "qfq_high": 11.0,
                    "qfq_low": 10.0,
                    "change_pct": 1.0,
                    "signal_score": 90.0,
                    "final_signal": True,
                    "adr5": 4.25,
                    "adr10": 5.25,
                    "adr20": 8.25,
                },
                {
                    "code": "000002",
                    "name": "Beta",
                    "date": pd.Timestamp("2026-07-17").date(),
                    "qfq_close": 20.0,
                    "qfq_high": 22.0,
                    "qfq_low": 20.0,
                    "change_pct": -1.0,
                    "signal_score": 70.0,
                    "final_signal": False,
                    "adr5": 3.5,
                    "adr10": 4.5,
                    "adr20": 6.5,
                },
            ]
        )

        with (
            patch.object(store, "latest_signals", return_value=latest.copy()),
            patch.object(store, "profiles", return_value=pd.DataFrame()),
            patch.object(store, "_merge_realtime_quotes", side_effect=lambda frame: (frame, {})),
            patch.object(store, "sparkline_prices", return_value={"000001": [9.0, 10.0]}),
        ):
            final = store.signals({"watchlist": ["final"]})
            all_market = store.signals({"watchlist": ["all"]})

        self.assertEqual(final["rows"][0]["code"], "000001")
        self.assertAlmostEqual(final["rows"][0]["adr5"], 4.25)
        self.assertAlmostEqual(final["rows"][0]["adr10"], 5.25)
        self.assertAlmostEqual(final["rows"][0]["adr20"], 8.25)
        self.assertEqual([row["code"] for row in all_market["rows"]], ["000001", "000002"])
        self.assertAlmostEqual(all_market["rows"][1]["adr20"], 6.5)

    def test_candidate_watchlist_backfills_latest_true_range_adr_fields(self) -> None:
        root = Path.cwd() / ".test_tmp" / "app_activation_adr_backfill"
        activation_root = root / "outputs" / "activation"
        activation_root.mkdir(parents=True, exist_ok=True)
        (activation_root / "2026-07-17_activation_candidates.csv").write_text(
            "\n".join(
                [
                    "activation_rank,code,name,date,event_date,tier,activation_tags,qfq_close,change_pct",
                    "1,000001,Alpha,2026-07-17,2026-07-17,primary,gap_up,10.0,1.0",
                ]
            ),
            encoding="utf-8-sig",
        )
        latest = pd.DataFrame(
            [
                {
                    "code": "000001",
                    "name": "Alpha",
                    "date": pd.Timestamp("2026-07-17").date(),
                    "qfq_close": 10.0,
                    "change_pct": 1.0,
                    "signal_score": 90.0,
                    "final_signal": True,
                    "adr5": 4.25,
                    "adr10": 5.25,
                    "adr20": 8.25,
                }
            ]
        )
        store = app.DataStore()

        with (
            patch.object(app, "ACTIVATION_DIR", activation_root),
            patch.object(store, "latest_signals", return_value=latest.copy()),
            patch.object(store, "profiles", return_value=pd.DataFrame()),
            patch.object(store, "_merge_realtime_quotes", side_effect=lambda frame: (frame, {})),
            patch.object(store, "sparkline_prices", return_value={"000001": [9.0, 10.0]}),
        ):
            result = store.signals({"watchlist": ["activation"], "sort": ["activation_rank"], "direction": ["asc"]})

        self.assertEqual(result["rows"][0]["code"], "000001")
        self.assertAlmostEqual(result["rows"][0]["adr5"], 4.25)
        self.assertAlmostEqual(result["rows"][0]["adr10"], 5.25)
        self.assertAlmostEqual(result["rows"][0]["adr20"], 8.25)

    def test_signals_can_sort_by_adr20(self) -> None:
        store = app.DataStore()
        latest = pd.DataFrame(
            [
                {
                    "code": "000001",
                    "name": "Low",
                    "date": pd.Timestamp("2026-07-17").date(),
                    "qfq_close": 10.0,
                    "change_pct": 1.0,
                    "signal_score": 90.0,
                    "final_signal": True,
                    "adr5": 3.0,
                    "adr10": 3.5,
                    "adr20": 4.0,
                },
                {
                    "code": "000002",
                    "name": "High",
                    "date": pd.Timestamp("2026-07-17").date(),
                    "qfq_close": 20.0,
                    "change_pct": 2.0,
                    "signal_score": 80.0,
                    "final_signal": True,
                    "adr5": 7.0,
                    "adr10": 7.5,
                    "adr20": 9.0,
                },
            ]
        )

        with (
            patch.object(store, "latest_signals", return_value=latest.copy()),
            patch.object(store, "profiles", return_value=pd.DataFrame()),
            patch.object(store, "_merge_realtime_quotes", side_effect=lambda frame: (frame, {})),
            patch.object(store, "sparkline_prices", return_value={"000001": [9.0, 10.0], "000002": [18.0, 20.0]}),
        ):
            result = store.signals({"watchlist": ["final"], "sort": ["adr20"], "direction": ["desc"]})

        self.assertEqual([row["code"] for row in result["rows"]], ["000002", "000001"])

    def test_watchlist_monitor_enabled_codes_are_normalized_and_toggled(self) -> None:
        store = app.DataStore()
        rows = [
            {
                "id": "watchlist-2",
                "name": "Watch",
                "system": False,
                "codes": ["1", "000002"],
                "monitor_enabled_codes": ["000002", "000003"],
                "monitor_line_settings": {"2": ["EMA21", "bad"], "000003": ["ema9"]},
            }
        ]

        normalized = store._normalize_watchlists(rows)

        self.assertEqual(normalized[0]["codes"], ["000001", "000002"])
        self.assertEqual(normalized[0]["monitor_enabled_codes"], ["000002"])
        self.assertEqual(normalized[0]["monitor_line_settings"], {"000002": ["ema21"]})

    def test_set_watchlist_monitor_enabled_updates_one_code(self) -> None:
        root = Path.cwd() / ".test_tmp" / "app_watchlist_monitor_enabled"
        root.mkdir(parents=True, exist_ok=True)
        watchlist_path = root / "watchlists.json"
        watchlist_path.write_text(
            '[{"id":"watchlist-2","name":"Watch","system":false,"codes":["000001","000002"],"monitor_enabled_codes":["000002"]}]',
            encoding="utf-8",
        )
        store = app.DataStore()

        with patch.object(app, "WATCHLIST_PATH", watchlist_path):
            result = store.set_watchlist_monitor_enabled("watchlist-2", "000001", True, ["ema21", "avwap"])
            rows = result["rows"]

        self.assertTrue(result["monitor_enabled"])
        self.assertEqual(result["monitor_lines"], ["ema21", "avwap"])
        self.assertEqual(rows[0]["monitor_enabled_codes"], ["000001", "000002"])
        self.assertEqual(rows[0]["monitor_line_settings"]["000001"], ["ema21", "avwap"])

    def test_custom_watchlist_signals_returns_default_monitor_lines_for_legacy_enabled_code(self) -> None:
        latest = pd.DataFrame(
            [
                {
                    "code": "000001",
                    "name": "Alpha",
                    "date": pd.Timestamp("2026-07-17").date(),
                    "qfq_close": 10.0,
                    "change_pct": 1.0,
                    "signal_score": 90.0,
                    "final_signal": True,
                },
                {
                    "code": "000002",
                    "name": "Beta",
                    "date": pd.Timestamp("2026-07-17").date(),
                    "qfq_close": 20.0,
                    "change_pct": 2.0,
                    "signal_score": 80.0,
                    "final_signal": True,
                },
            ]
        )
        store = app.DataStore()

        with (
            patch.object(store, "latest_signals", return_value=latest.copy()),
            patch.object(store, "profiles", return_value=pd.DataFrame()),
            patch.object(store, "get_watchlist", return_value={"id": "watchlist-2", "codes": ["000001", "000002"], "monitor_enabled_codes": ["000001"]}),
            patch.object(store, "_merge_realtime_quotes", side_effect=lambda frame: (frame, {})),
            patch.object(store, "sparkline_prices", return_value={"000001": [9.0, 10.0], "000002": [18.0, 20.0]}),
        ):
            result = store.signals({"watchlist": ["custom:watchlist-2"]})

        by_code = {row["code"]: row for row in result["rows"]}
        self.assertEqual(by_code["000001"]["monitor_lines"], ["ema9", "ema21", "avwap"])
        self.assertEqual(by_code["000002"]["monitor_lines"], [])

    def test_latest_market_decision_report_uses_new_report_directory(self) -> None:
        report_root = Path.cwd() / ".test_tmp" / "market_decision_reports"
        older = report_root / "2026-06-23_report"
        newer = report_root / "2026-06-24_report"
        older.mkdir(parents=True, exist_ok=True)
        newer.mkdir(parents=True, exist_ok=True)
        (older / "A股市场与板块决策报告_2026-06-23.html").write_text("old", encoding="utf-8")
        (newer / "A股市场与板块决策报告_2026-06-24.html").write_text("new", encoding="utf-8")

        with patch.object(app, "MARKET_DECISION_DIR", report_root):
            report = app._latest_market_decision_report()

        self.assertIsNotNone(report)
        self.assertEqual(report["date"], "2026-06-24")
        self.assertEqual(report["url"], "/reports/market-decision")
        self.assertTrue(report["path"].endswith("A股市场与板块决策报告_2026-06-24.html"))

    def test_latest_profile_industry_report_uses_newest_html(self) -> None:
        report_root = Path.cwd() / ".test_tmp" / "profile_industry_reports"
        report_root.mkdir(parents=True, exist_ok=True)
        older = report_root / "final_signal_profile_industry_report_2026-06-23.html"
        newer = report_root / "final_signal_profile_industry_report_2026-06-24.html"
        older.write_text("old", encoding="utf-8")
        newer.write_text("new", encoding="utf-8")

        with patch.object(app, "PROFILE_INDUSTRY_REPORT_DIR", report_root):
            report = app._latest_profile_industry_report()

        self.assertIsNotNone(report)
        self.assertEqual(report["date"], "2026-06-24")
        self.assertEqual(report["url"], "/reports/profile-industry")
        self.assertTrue(report["path"].endswith("final_signal_profile_industry_report_2026-06-24.html"))

    def test_latest_market_health_report_uses_newest_date_directory(self) -> None:
        report_root = Path.cwd() / ".test_tmp" / "market_health_reports"
        older = report_root / "2026-06-23"
        newer = report_root / "2026-06-24"
        older.mkdir(parents=True, exist_ok=True)
        newer.mkdir(parents=True, exist_ok=True)
        (older / "report.html").write_text("old", encoding="utf-8")
        (newer / "report.html").write_text("new", encoding="utf-8")

        with patch.object(app, "MARKET_HEALTH_REPORT_DIR", report_root):
            report = app._latest_market_health_report()

        self.assertIsNotNone(report)
        self.assertEqual(report["date"], "2026-06-24")
        self.assertEqual(report["url"], "/reports/market-health")
        self.assertTrue(report["path"].endswith("2026-06-24\\report.html"))

    def test_market_observation_page_embeds_latest_market_health_report(self) -> None:
        html = (app.STATIC_DIR / "index.html").read_text(encoding="utf-8")
        javascript = (app.STATIC_DIR / "app.js").read_text(encoding="utf-8")

        self.assertIn('title="市场观察"', html)
        self.assertIn("<h1>市场观察</h1>", html)
        self.assertIn('id="indexStrengthFrame"', html)
        self.assertNotIn(">指数强弱<", html)
        self.assertIn('/api/reports/market-health', javascript)

    def test_latest_enhanced_vcp_candidates_uses_newest_daily_csv(self) -> None:
        vcp_root = Path.cwd() / ".test_tmp" / "enhanced_vcp_latest"
        vcp_root.mkdir(parents=True, exist_ok=True)
        older = vcp_root / "2026-06-25_enhanced_vcp_candidates.csv"
        newer = vcp_root / "2026-06-26_enhanced_vcp_candidates.csv"
        older.write_text("code,name\n000001,Alpha\n", encoding="utf-8-sig")
        newer.write_text("code,name\n000002,Beta\n", encoding="utf-8-sig")

        with patch.object(app, "ENHANCED_VCP_DIR", vcp_root):
            path = app._latest_enhanced_vcp_candidates_path()

        self.assertEqual(path, newer)

    def test_latest_cold_start_rps_candidates_uses_newest_daily_csv(self) -> None:
        cold_root = Path.cwd() / ".test_tmp" / "cold_start_latest"
        cold_root.mkdir(parents=True, exist_ok=True)
        older = cold_root / "2026-06-25_cold_start_rps_candidates.csv"
        newer = cold_root / "2026-06-26_cold_start_rps_candidates.csv"
        older.write_text("code,name\n000001,Alpha\n", encoding="utf-8-sig")
        newer.write_text("code,name\n000002,Beta\n", encoding="utf-8-sig")

        with patch.object(app, "COLD_START_RPS_DIR", cold_root):
            path = app._latest_cold_start_rps_candidates_path()

        self.assertEqual(path, newer)

    def test_latest_gap_up_rps_candidates_uses_newest_daily_csv(self) -> None:
        gap_root = Path.cwd() / ".test_tmp" / "gap_up_latest"
        gap_root.mkdir(parents=True, exist_ok=True)
        older = gap_root / "2026-06-25_gap_up_rps_candidates.csv"
        newer = gap_root / "2026-06-26_gap_up_rps_candidates.csv"
        older.write_text("code,name\n000001,Alpha\n", encoding="utf-8-sig")
        newer.write_text("code,name\n000002,Beta\n", encoding="utf-8-sig")

        with patch.object(app, "GAP_UP_RPS_DIR", gap_root):
            path = app._latest_gap_up_rps_candidates_path()

        self.assertEqual(path, newer)

    def test_activation_watchlist_hides_watch_tier_by_default(self) -> None:
        root = Path.cwd() / ".test_tmp" / "app_activation_watchlist"
        data_dir = root / "data"
        analysis_dir = data_dir / "analysis"
        activation_root = root / "outputs" / "activation"
        analysis_dir.mkdir(parents=True, exist_ok=True)
        activation_root.mkdir(parents=True, exist_ok=True)
        pd.DataFrame(
            {
                "code": ["000001", "000002"],
                "market": ["sz", "sz"],
                "name": ["Primary", "Watch"],
                "date": [pd.Timestamp("2026-07-03")] * 2,
                "qfq_close": [11.0, 22.0],
                "final_signal": [True, False],
                "signal_score": [90.0, 70.0],
            }
        ).to_parquet(analysis_dir / "latest_signals.parquet", index=False)
        pd.DataFrame(
            {
                "code": ["000001", "000002", "000001", "000002"],
                "date": [pd.Timestamp("2026-07-02")] * 2 + [pd.Timestamp("2026-07-03")] * 2,
                "qfq_close": [10.0, 20.0, 11.0, 22.0],
            }
        ).to_parquet(analysis_dir / "stock_daily_factors.parquet", index=False)
        (activation_root / "2026-07-03_activation_candidates.csv").write_text(
            "\n".join(
                [
                    "activation_rank,code,name,date,event_date,tier,activation_tags,current_rps20_or30_max,qfq_close,change_pct",
                    "1,000001,Primary,2026-07-03,2026-07-03,primary,gap_up,96.0,11.0,10.0",
                    "2,000002,Watch,2026-07-03,2026-07-03,watch,cold_start,92.0,22.0,",
                ]
            ),
            encoding="utf-8-sig",
        )

        store = app.DataStore()
        with patch.object(app, "DATA_DIR", data_dir), patch.object(app, "ACTIVATION_DIR", activation_root):
            primary = store.signals({"watchlist": ["activation"], "sort": ["activation_rank"], "direction": ["asc"]})
            with_watch = store.signals(
                {
                    "watchlist": ["activation"],
                    "sort": ["activation_rank"],
                    "direction": ["asc"],
                    "include_watch": ["1"],
                }
            )

        self.assertEqual(primary["count"], 1)
        self.assertEqual(primary["rows"][0]["code"], "000001")
        self.assertEqual(with_watch["count"], 2)
        self.assertEqual([row["code"] for row in with_watch["rows"]], ["000001", "000002"])
        self.assertAlmostEqual(with_watch["rows"][1]["change_pct"], 10.0)

    def test_pullback_base_watchlist_loads_latest_candidates(self) -> None:
        root = Path.cwd() / ".test_tmp" / "app_pullback_base_watchlist"
        data_dir = root / "data"
        analysis_dir = data_dir / "analysis"
        pullback_root = root / "outputs" / "pullback_base"
        analysis_dir.mkdir(parents=True, exist_ok=True)
        pullback_root.mkdir(parents=True, exist_ok=True)
        pd.DataFrame(
            {
                "code": ["000101"],
                "market": ["sz"],
                "name": ["Pullback"],
                "date": [pd.Timestamp("2026-07-03")],
                "qfq_close": [103.0],
                "final_signal": [False],
                "signal_score": [92.0],
            }
        ).to_parquet(analysis_dir / "latest_signals.parquet", index=False)
        pd.DataFrame(
            {
                "code": ["000101", "000101"],
                "date": [pd.Timestamp("2026-07-02"), pd.Timestamp("2026-07-03")],
                "qfq_close": [100.0, 103.0],
            }
        ).to_parquet(analysis_dir / "stock_daily_factors.parquet", index=False)
        (pullback_root / "2026-07-03_pullback_base_candidates.csv").write_text(
            (
                "setup_rank,code,market,name,date,event_date,setup_tags,qfq_close,change_pct,nearby_ema,"
                "ema_deviation_pct,rps_30,signal_score\n"
                "1,000101,sz,Pullback,2026-07-03,2026-07-03,ma_pullback,,,MA50,1.8,94.0,92.0\n"
            ),
            encoding="utf-8-sig",
        )

        store = app.DataStore()
        with patch.object(app, "DATA_DIR", data_dir), patch.object(app, "PULLBACK_BASE_DIR", pullback_root):
            result = store.signals({"watchlist": ["pullback-base"], "sort": ["setup_rank"], "direction": ["asc"]})

        self.assertEqual(result["count"], 1)
        self.assertEqual(result["rows"][0]["code"], "000101")
        self.assertEqual(result["rows"][0]["setup_tags"], "ma_pullback")
        self.assertAlmostEqual(result["rows"][0]["qfq_close"], 103.0)
        self.assertAlmostEqual(result["rows"][0]["change_pct"], 3.0)

    def test_vcp_watchlist_loads_latest_candidate_codes(self) -> None:
        root = Path.cwd() / ".test_tmp" / "app_vcp_watchlist"
        data_dir = root / "data"
        analysis_dir = data_dir / "analysis"
        vcp_root = root / "outputs" / "enhanced_vcp"
        analysis_dir.mkdir(parents=True, exist_ok=True)
        vcp_root.mkdir(parents=True, exist_ok=True)
        pd.DataFrame(
            {
                "code": ["000001", "000002", "000003"],
                "market": ["sz", "sz", "sh"],
                "name": ["Alpha", "Beta", "Gamma"],
                "date": [pd.Timestamp("2026-06-26")] * 3,
                "qfq_close": [11.0, 22.0, 33.0],
                "amount": [100.0, 200.0, 300.0],
                "volume": [10.0, 20.0, 30.0],
                "turnover_rate": [1.0, 2.0, 3.0],
                "rps_20": [80.0, 81.0, 82.0],
                "rps_30": [90.0, 91.0, 92.0],
                "rps_50": [85.0, 86.0, 87.0],
                "rps_120": [70.0, 71.0, 72.0],
                "rps_250": [60.0, 61.0, 62.0],
                "final_signal": [True, True, True],
                "signal_source": ["MRGC", "MRGC", "QSXG"],
                "signal_score": [80.0, 95.0, 70.0],
                "qsxg_final": [False, False, True],
                "mrgc_watch_final": [True, True, False],
            }
        ).to_parquet(analysis_dir / "latest_signals.parquet", index=False)
        pd.DataFrame(
            {
                "code": ["000001", "000002", "000003", "000001", "000002", "000003"],
                "date": [pd.Timestamp("2026-06-25")] * 3 + [pd.Timestamp("2026-06-26")] * 3,
                "qfq_close": [10.0, 20.0, 30.0, 11.0, 22.0, 33.0],
            }
        ).to_parquet(analysis_dir / "stock_daily_factors.parquet", index=False)
        (vcp_root / "2026-06-26_enhanced_vcp_candidates.csv").write_text(
            "code,name\n000002,Beta\n000003,Gamma\n",
            encoding="utf-8-sig",
        )
        (vcp_root / "2026-06-26_enhanced_vcp_metadata.json").write_text(
            '{"screen":"enhanced_vcp","status":"degraded","as_of_date":"2026-06-26",'
            '"active_engines":["user_vcp"],"disabled_engines":["stock_pattern_vcpu"]}',
            encoding="utf-8",
        )

        store = app.DataStore()
        with patch.object(app, "DATA_DIR", data_dir), patch.object(app, "ENHANCED_VCP_DIR", vcp_root):
            result = store.signals({"watchlist": ["vcp"], "sort": ["signal_score"], "direction": ["desc"]})

        self.assertEqual(result["count"], 2)
        self.assertEqual([row["code"] for row in result["rows"]], ["000002", "000003"])
        self.assertEqual(result["screen"]["status"], "degraded")
        self.assertEqual(result["screen"]["active_engines"], ["user_vcp"])

    def test_vcp_system_pool_is_exposed_in_frontend(self) -> None:
        javascript = (app.STATIC_DIR / "app.js").read_text(encoding="utf-8")

        self.assertIn('{ id: "vcp", name:', javascript)
        self.assertIn('system: true', javascript)

        self.assertIn('["activation", "pullback-base", "vcp"]', javascript)

    def test_cold_start_watchlist_loads_latest_candidates(self) -> None:
        root = Path.cwd() / ".test_tmp" / "app_cold_start_watchlist"
        data_dir = root / "data"
        analysis_dir = data_dir / "analysis"
        cold_root = root / "outputs" / "cold_start_rps"
        analysis_dir.mkdir(parents=True, exist_ok=True)
        cold_root.mkdir(parents=True, exist_ok=True)
        pd.DataFrame(
            {
                "code": ["000001", "000002", "000003"],
                "market": ["sz", "sz", "sh"],
                "name": ["Alpha", "Beta", "Gamma"],
                "date": [pd.Timestamp("2026-06-26")] * 3,
                "qfq_close": [11.0, 22.0, 33.0],
                "amount": [100.0, 200.0, 300.0],
                "volume": [10.0, 20.0, 30.0],
                "turnover_rate": [1.0, 2.0, 3.0],
                "rps_20": [80.0, 96.0, 94.0],
                "rps_30": [90.0, 95.0, 93.0],
                "rps_50": [85.0, 86.0, 87.0],
                "rps_120": [70.0, 71.0, 72.0],
                "rps_250": [60.0, 61.0, 62.0],
                "final_signal": [False, False, True],
                "signal_source": ["", "", "QSXG"],
                "signal_score": [80.0, 95.0, 70.0],
                "qsxg_final": [False, False, True],
                "mrgc_watch_final": [False, False, False],
            }
        ).to_parquet(analysis_dir / "latest_signals.parquet", index=False)
        pd.DataFrame(
            {
                "code": ["000001", "000002", "000003", "000001", "000002", "000003"],
                "date": [pd.Timestamp("2026-06-25")] * 3 + [pd.Timestamp("2026-06-26")] * 3,
                "qfq_close": [10.0, 20.0, 30.0, 11.0, 22.0, 33.0],
            }
        ).to_parquet(analysis_dir / "stock_daily_factors.parquet", index=False)
        (cold_root / "2026-06-26_cold_start_rps_candidates.csv").write_text(
            "\n".join(
                [
                    "rank,code,name,date,qfq_close,current_final_signal,current_rps20_or30_max,rps_20,rps_30,recent_new_high_dates,half_year_final_signal_days,latest_offset_final_signal_days",
                    "1,000003,Gamma,2026-06-26,33.0,True,94.0,94.0,93.0,2026-06-26,1,1",
                    "2,000002,Beta,2026-06-26,22.0,False,96.0,96.0,95.0,2026-06-26,0,0",
                ]
            ),
            encoding="utf-8-sig",
        )

        store = app.DataStore()
        with patch.object(app, "DATA_DIR", data_dir), patch.object(app, "COLD_START_RPS_DIR", cold_root):
            result = store.signals(
                {
                    "watchlist": ["cold-start"],
                    "sort": ["current_rps20_or30_max"],
                    "direction": ["desc"],
                }
            )

        self.assertEqual(result["count"], 2)
        self.assertEqual([row["code"] for row in result["rows"]], ["000002", "000003"])
        self.assertEqual(result["rows"][0]["recent_new_high_dates"], "2026-06-26")
        self.assertEqual(result["rows"][0]["half_year_final_signal_days"], 0)

    def test_gap_up_watchlist_loads_latest_candidates(self) -> None:
        root = Path.cwd() / ".test_tmp" / "app_gap_up_watchlist"
        data_dir = root / "data"
        analysis_dir = data_dir / "analysis"
        gap_root = root / "outputs" / "gap_up_rps"
        analysis_dir.mkdir(parents=True, exist_ok=True)
        gap_root.mkdir(parents=True, exist_ok=True)
        pd.DataFrame(
            {
                "code": ["000001", "000002", "000003"],
                "market": ["sz", "sz", "sh"],
                "name": ["Alpha", "Beta", "Gamma"],
                "date": [pd.Timestamp("2026-06-26")] * 3,
                "qfq_close": [11.0, 22.0, 33.0],
                "amount": [100.0, 200.0, 300.0],
                "volume": [10.0, 20.0, 30.0],
                "turnover_rate": [1.0, 2.0, 3.0],
                "rps_20": [80.0, 96.0, 94.0],
                "rps_30": [90.0, 95.0, 93.0],
                "rps_50": [85.0, 86.0, 87.0],
                "rps_120": [70.0, 71.0, 72.0],
                "rps_250": [60.0, 61.0, 62.0],
                "final_signal": [False, False, True],
                "signal_source": ["", "", "QSXG"],
                "signal_score": [80.0, 95.0, 70.0],
                "qsxg_final": [False, False, True],
                "mrgc_watch_final": [False, False, False],
            }
        ).to_parquet(analysis_dir / "latest_signals.parquet", index=False)
        pd.DataFrame(
            {
                "code": ["000001", "000002", "000003", "000001", "000002", "000003"],
                "date": [pd.Timestamp("2026-06-25")] * 3 + [pd.Timestamp("2026-06-26")] * 3,
                "qfq_close": [10.0, 20.0, 30.0, 11.0, 22.0, 33.0],
            }
        ).to_parquet(analysis_dir / "stock_daily_factors.parquet", index=False)
        (gap_root / "2026-06-26_gap_up_rps_candidates.csv").write_text(
            "\n".join(
                [
                    "rank,code,name,date,qfq_close,current_rps20_or30_max,rps_20,rps_30,latest_gap_up_date,latest_gap_up_pct,latest_gap_close_position_pct,recent_rps_hit_days,recent_gap_up_days",
                    "1,000003,Gamma,2026-06-26,33.0,94.0,94.0,93.0,2026-06-25,5.2,70.0,1,1",
                    "2,000002,Beta,2026-06-26,22.0,96.0,96.0,95.0,2026-06-26,6.1,80.0,1,1",
                ]
            ),
            encoding="utf-8-sig",
        )

        store = app.DataStore()
        with patch.object(app, "DATA_DIR", data_dir), patch.object(app, "GAP_UP_RPS_DIR", gap_root):
            result = store.signals(
                {
                    "watchlist": ["gap-up"],
                    "sort": ["latest_gap_up_date"],
                    "direction": ["desc"],
                }
            )

        self.assertEqual(result["count"], 2)
        self.assertEqual([row["code"] for row in result["rows"]], ["000002", "000003"])
        self.assertEqual(result["rows"][0]["latest_gap_up_date"], "2026-06-26")
        self.assertAlmostEqual(result["rows"][0]["latest_gap_up_pct"], 6.1)

    def test_ema_pullback_watchlist_filters_recent_signal_rps_and_near_ema(self) -> None:
        data_dir = Path.cwd() / ".test_tmp" / "app_ma_pullback"
        analysis_dir = data_dir / "analysis"
        daily_dir = data_dir / "daily_qfq"
        analysis_dir.mkdir(parents=True, exist_ok=True)
        daily_dir.mkdir(parents=True, exist_ok=True)
        dates = pd.date_range("2026-05-25", periods=25, freq="B")
        rows = []
        signal_rows = []
        latest_rows = []
        for code, latest_close, latest_rps30, signal_hit, recent_rps30_hit, recent_rps20_hit in [
            ("000001", 101.0, 99.0, True, True, False),
            ("000002", 101.0, 98.5, False, True, False),
            ("000003", 120.0, 99.5, True, True, False),
            ("000004", 101.0, 89.0, True, True, False),
            ("000005", 101.0, 97.0, True, False, True),
            ("000006", 101.0, 99.1, True, True, False),
            ("000007", 101.0, 99.0, True, True, False),
            ("000008", 101.0, 99.0, True, True, False),
        ]:
            for idx, day in enumerate(dates):
                close = latest_close if idx == len(dates) - 1 else 100.0
                rps30 = latest_rps30 if idx == len(dates) - 1 else (99.2 if recent_rps30_hit and idx == len(dates) - 3 else 80.0)
                rps20 = 92.0 if idx == len(dates) - 1 and code == "000005" else (99.3 if recent_rps20_hit and idx == len(dates) - 3 else 80.0)
                rows.append(
                    {
                        "code": code,
                        "market": "sz",
                        "name": f"Stock{code[-1]}",
                        "date": day,
                        "qfq_high": close,
                        "qfq_low": close,
                        "qfq_close": close,
                        "amount": 100.0,
                        "volume": 10.0,
                        "turnover_rate": 1.0,
                        "rps_20": rps20,
                        "rps_30": rps30,
                        "rps_50": 91.0 if code != "000004" else 89.0,
                        "rps_120": 70.0,
                        "rps_250": 60.0,
                    }
                )
                signal_rows.append(
                    {
                        "code": code,
                        "date": day,
                        "final_signal": bool(signal_hit and idx == len(dates) - 5),
                        "signal_source": "MRGC",
                        "signal_score": 90.0,
                        "qsxg_final": False,
                        "mrgc_watch_final": True,
                    }
                )
            latest_rows.append(
                {
                    "code": code,
                    "market": "sz",
                    "name": f"Stock{code[-1]}",
                    "date": dates[-1],
                    "qfq_close": latest_close,
                    "final_signal": signal_hit,
                }
            )
        factor_frame = pd.DataFrame(rows)
        daily_frame = factor_frame.copy()
        daily_frame.loc[daily_frame["code"].eq("000006"), "qfq_close"] = 80.0
        daily_frame.loc[
            daily_frame["code"].eq("000006") & daily_frame["date"].eq(dates[-1]),
            "qfq_close",
        ] = 120.0
        first_date = dates[0]
        daily_frame.loc[
            daily_frame["code"].eq("000007") & daily_frame["date"].eq(first_date),
            ["qfq_high", "qfq_low", "qfq_close"],
        ] = 200.0
        high_pullback_date = dates[-10]
        low_pullback_date = dates[-5]
        daily_frame.loc[
            daily_frame["code"].eq("000008") & daily_frame["date"].eq(high_pullback_date),
            "qfq_high",
        ] = 140.0
        daily_frame.loc[
            daily_frame["code"].eq("000008") & daily_frame["date"].eq(low_pullback_date),
            "qfq_low",
        ] = 100.0
        factor_frame.to_parquet(analysis_dir / "stock_daily_factors.parquet", index=False)
        for code in daily_frame["code"].unique():
            daily_frame[daily_frame["code"].eq(code)].to_parquet(daily_dir / f"{code}.parquet", index=False)
        pd.DataFrame(signal_rows).to_parquet(analysis_dir / "stock_daily_signals.parquet", index=False)
        pd.DataFrame(latest_rows).to_parquet(analysis_dir / "latest_signals.parquet", index=False)

        store = app.DataStore()
        with patch.object(app, "DATA_DIR", data_dir):
            result = store.signals({"watchlist": ["ma-pullback"], "sort": ["rps_30"], "direction": ["desc"]})

        self.assertEqual(result["count"], 2)
        self.assertEqual([row["code"] for row in result["rows"]], ["000001", "000005"])
        row = result["rows"][0]
        self.assertEqual(row["code"], "000001")
        self.assertEqual(row["nearby_ema"], "EMA9")
        self.assertLessEqual(abs(row["ema_deviation_pct"]), 3.0)
        self.assertGreater(row["close_to_250d_high_pct"], 80.0)
        self.assertLessEqual(row["high20_pullback_pct"], 25.0)
        self.assertAlmostEqual(row["change_pct"], 1.0)
        rps20_only = result["rows"][1]
        self.assertTrue(rps20_only["recent_rps20_or_30_gt98"])
        self.assertTrue(rps20_only["recent_rps20_gt98"])
        self.assertFalse(rps20_only["recent_rps30_gt98"])
        self.assertGreater(rps20_only["max_rps20_20d"], 98.0)

    def test_ema_pullback_watchlist_can_use_precomputed_csv(self) -> None:
        root = Path.cwd() / ".test_tmp" / "app_ma_pullback_precomputed"
        data_dir = root / "data"
        analysis_dir = data_dir / "analysis"
        ema_root = root / "outputs" / "ema_pullback"
        analysis_dir.mkdir(parents=True, exist_ok=True)
        ema_root.mkdir(parents=True, exist_ok=True)
        pd.DataFrame(
            {
                "code": ["000001"],
                "market": ["sz"],
                "name": ["Alpha"],
                "date": [pd.Timestamp("2026-07-03")],
                "qfq_close": [10.0],
                "final_signal": [True],
                "signal_score": [90.0],
            }
        ).to_parquet(analysis_dir / "latest_signals.parquet", index=False)
        pd.DataFrame(
            {
                "code": ["000001", "000001"],
                "date": [pd.Timestamp("2026-07-02"), pd.Timestamp("2026-07-03")],
                "qfq_close": [9.0, 10.0],
            }
        ).to_parquet(analysis_dir / "stock_daily_factors.parquet", index=False)
        (ema_root / "2026-07-03_ema_pullback_candidates.csv").write_text(
            (
                "code,market,name,date,qfq_close,change_pct,nearby_ema,"
                "ema_deviation_pct,rps_30,signal_score\n"
                "000001,sz,Alpha,2026-07-03,10.0,11.1,EMA9,1.2,99.0,90.0\n"
            ),
            encoding="utf-8-sig",
        )

        store = app.DataStore()
        with (
            patch.object(app, "DATA_DIR", data_dir),
            patch.object(app, "EMA_PULLBACK_DIR", ema_root),
            patch.object(app, "USE_PRECOMPUTED_SCREENS", True),
        ):
            result = store.signals({"watchlist": ["ma-pullback"], "sort": ["rps_30"], "direction": ["desc"]})

        self.assertEqual(result["count"], 1)
        self.assertEqual(result["rows"][0]["code"], "000001")
        self.assertEqual(result["rows"][0]["nearby_ema"], "EMA9")
        self.assertAlmostEqual(result["rows"][0]["ema_deviation_pct"], 1.2)

    def test_persistent_signal_ma_pullback_watchlist_uses_recent_five_day_low(self) -> None:
        data_dir = Path.cwd() / ".test_tmp" / "app_persistent_ma_pullback"
        analysis_dir = data_dir / "analysis"
        daily_dir = data_dir / "daily_qfq"
        analysis_dir.mkdir(parents=True, exist_ok=True)
        daily_dir.mkdir(parents=True, exist_ok=True)
        dates = pd.date_range("2025-06-30", periods=260, freq="B")
        rows = []
        signal_rows = []
        latest_rows = []
        for code, recent_low in [("000101", 98.0), ("000102", 92.0)]:
            for idx, day in enumerate(dates):
                close = 100.0
                high = 101.0
                low = 99.5
                volume = 100.0
                if idx == len(dates) - 4:
                    close = 99.0
                    high = 100.0
                    low = recent_low
                    volume = 150.0
                elif idx == len(dates) - 1:
                    close = 103.0
                    high = 104.0
                    low = 102.0
                    volume = 120.0
                rows.append(
                    {
                        "code": code,
                        "market": "sz",
                        "name": f"Persistent{code[-1]}",
                        "date": day,
                        "qfq_open": 100.0,
                        "qfq_high": high,
                        "qfq_low": low,
                        "qfq_close": close,
                        "amount": 1000.0,
                        "volume": volume,
                        "turnover_rate": 1.0,
                        "rps_20": 90.0,
                        "rps_30": 95.0 if code == "000101" else 94.0,
                        "rps_50": 93.0,
                        "rps_120": 80.0,
                        "rps_250": 70.0,
                    }
                )
                signal_rows.append(
                    {
                        "code": code,
                        "date": day,
                        "final_signal": 10 <= idx < 120,
                        "signal_source": "QSXG",
                        "signal_score": 90.0,
                    }
                )
            latest_rows.append(
                {
                    "code": code,
                    "market": "sz",
                    "name": f"Persistent{code[-1]}",
                    "date": dates[-1],
                    "qfq_close": 103.0,
                    "final_signal": False,
                    "signal_source": "",
                    "signal_score": 0.0,
                }
            )
        daily_frame = pd.DataFrame(rows)
        factor_frame = daily_frame.copy()
        factor_frame.loc[factor_frame["code"].eq("000102"), "qfq_close"] = 92.0
        factor_frame.to_parquet(analysis_dir / "stock_daily_factors.parquet", index=False)
        for code in daily_frame["code"].unique():
            daily_frame[daily_frame["code"].eq(code)].to_parquet(daily_dir / f"{code}.parquet", index=False)
        pd.DataFrame(signal_rows).to_parquet(analysis_dir / "stock_daily_signals.parquet", index=False)
        pd.DataFrame(latest_rows).to_parquet(analysis_dir / "latest_signals.parquet", index=False)

        store = app.DataStore()
        with patch.object(app, "DATA_DIR", data_dir):
            result = store.signals(
                {
                    "watchlist": ["persistent-ma-pullback"],
                    "sort": ["pullback_low_date"],
                    "direction": ["desc"],
                }
            )

        self.assertEqual(result["count"], 1)
        row = result["rows"][0]
        self.assertEqual(row["code"], "000101")
        self.assertEqual(row["nearby_ma"], "MA50")
        self.assertEqual(row["nearby_ema"], "MA50")
        self.assertGreaterEqual(row["signal_days_250"], 110)
        self.assertEqual(row["matched_signal_window"], "250d>=110")
        self.assertLessEqual(abs(row["ma_deviation_pct"]), 3.0)

    def test_persistent_ma_pullback_watchlist_can_use_precomputed_csv(self) -> None:
        root = Path.cwd() / ".test_tmp" / "app_persistent_ma_pullback_precomputed"
        data_dir = root / "data"
        analysis_dir = data_dir / "analysis"
        persistent_root = root / "outputs" / "persistent_signal_ma_pullback"
        analysis_dir.mkdir(parents=True, exist_ok=True)
        persistent_root.mkdir(parents=True, exist_ok=True)
        pd.DataFrame(
            {
                "code": ["000101"],
                "market": ["sz"],
                "name": ["Persistent"],
                "date": [pd.Timestamp("2026-07-03")],
                "qfq_close": [103.0],
                "final_signal": [False],
                "signal_score": [0.0],
            }
        ).to_parquet(analysis_dir / "latest_signals.parquet", index=False)
        pd.DataFrame(
            {
                "code": ["000101", "000101"],
                "date": [pd.Timestamp("2026-07-02"), pd.Timestamp("2026-07-03")],
                "qfq_close": [100.0, 103.0],
            }
        ).to_parquet(analysis_dir / "stock_daily_factors.parquet", index=False)
        (persistent_root / "2026-07-03_persistent_signal_ma_pullback_candidates.csv").write_text(
            (
                "code,market,name,date,qfq_close,change_pct,nearby_ma,ma_deviation_pct,"
                "pullback_low_date,signal_days_250,rps_30,signal_score\n"
                "000101,sz,Persistent,2026-07-03,103.0,3.0,MA50,1.8,2026-07-03,158,94.0,92.0\n"
            ),
            encoding="utf-8-sig",
        )

        store = app.DataStore()
        with (
            patch.object(app, "DATA_DIR", data_dir),
            patch.object(app, "PERSISTENT_SIGNAL_MA_PULLBACK_DIR", persistent_root),
            patch.object(app, "USE_PRECOMPUTED_SCREENS", True),
        ):
            result = store.signals(
                {
                    "watchlist": ["persistent-ma-pullback"],
                    "sort": ["pullback_low_date"],
                    "direction": ["desc"],
                }
            )

        self.assertEqual(result["count"], 1)
        self.assertEqual(result["rows"][0]["code"], "000101")
        self.assertEqual(result["rows"][0]["nearby_ma"], "MA50")
        self.assertEqual(result["rows"][0]["signal_days_250"], 158)

    def test_chart_returns_ema_lines_for_kline_page(self) -> None:
        data_dir = Path.cwd() / ".test_tmp" / "app_chart_ema"
        daily_dir = data_dir / "daily_qfq"
        analysis_dir = data_dir / "analysis"
        metadata_dir = data_dir / "metadata"
        daily_dir.mkdir(parents=True, exist_ok=True)
        analysis_dir.mkdir(parents=True, exist_ok=True)
        metadata_dir.mkdir(parents=True, exist_ok=True)
        dates = pd.date_range("2026-06-01", periods=30, freq="B")
        pd.DataFrame(
            {
                "code": ["000001"] * len(dates),
                "market": ["sz"] * len(dates),
                "date": dates,
                "raw_open": range(10, 40),
                "raw_high": range(11, 41),
                "raw_low": range(9, 39),
                "raw_close": range(10, 40),
                "qfq_open": range(10, 40),
                "qfq_high": range(11, 41),
                "qfq_low": range(9, 39),
                "qfq_close": range(10, 40),
                "amount": [1000.0] * len(dates),
                "volume": [100.0] * len(dates),
            }
        ).to_parquet(daily_dir / "000001.parquet", index=False)
        pd.DataFrame(
            {
                "code": ["000001"],
                "market": ["sz"],
                "name": ["Alpha"],
                "date": [dates[-1]],
                "qfq_close": [39.0],
                "final_signal": [True],
                "signal_source": ["MRGC"],
                "signal_score": [90.0],
            }
        ).to_parquet(analysis_dir / "latest_signals.parquet", index=False)
        pd.DataFrame(
            {
                "code": ["000001"] * len(dates),
                "date": dates,
                "qfq_close": range(10, 40),
                "rps_30": [90.0] * len(dates),
                "rps_50": [91.0] * len(dates),
                "rps_120": [92.0] * len(dates),
                "rps_250": [93.0] * len(dates),
                "turnover_rate": [2.5] * len(dates),
            }
        ).to_parquet(analysis_dir / "stock_daily_factors.parquet", index=False)
        pd.DataFrame(
            {
                "code": ["000001"],
                "report_date": [pd.Timestamp("2026-03-31")],
                "total_shares": [100_000_000.0],
                "float_shares": [40_000_000.0],
            }
        ).to_parquet(metadata_dir / "latest_share_capital.parquet", index=False)
        pd.DataFrame(
            {
                "code": ["000001"],
                "date": [pd.Timestamp("2026-04-15")],
                "category": [9],
                "fenhong": [4000.0],
                "peigujia": [10000.0],
                "songzhuangu": [6000.0],
                "peigu": [15000.0],
            }
        ).to_parquet(metadata_dir / "gbbq_events.parquet", index=False)

        store = app.DataStore()
        with patch.object(app, "DATA_DIR", data_dir), patch.object(store, "realtime_quote_for_code", return_value=None):
            result = store.chart("000001", limit=0)

        last = result["rows"][-1]
        self.assertIn("ema9", last)
        self.assertIn("ema21", last)
        self.assertIn("ema50", last)
        self.assertGreater(last["ema9"], last["ema21"])
        self.assertEqual(last["turnover_rate"], 2.5)
        self.assertEqual(result["stock"]["total_market_cap"], 5_850_000_000.0)
        self.assertEqual(result["stock"]["float_market_cap"], 2_340_000_000.0)
        self.assertEqual(result["stock"]["share_capital_report_date"], "2026-04-15")

    def test_chart_realtime_bar_uses_tencent_volume_lots_for_avwap(self) -> None:
        data_dir = Path.cwd() / ".test_tmp" / "app_chart_realtime_avwap"
        daily_dir = data_dir / "daily_qfq"
        analysis_dir = data_dir / "analysis"
        daily_dir.mkdir(parents=True, exist_ok=True)
        analysis_dir.mkdir(parents=True, exist_ok=True)
        dates = pd.to_datetime(["2026-07-10", "2026-07-13"])
        pd.DataFrame(
            {
                "code": ["603259", "603259"],
                "market": ["sh", "sh"],
                "date": dates,
                "raw_open": [100.0, 100.0],
                "raw_high": [100.0, 100.0],
                "raw_low": [100.0, 100.0],
                "raw_close": [100.0, 100.0],
                "qfq_open": [100.0, 100.0],
                "qfq_high": [100.0, 100.0],
                "qfq_low": [100.0, 100.0],
                "qfq_close": [100.0, 100.0],
                "amount": [10_000_000.0, 10_000_000.0],
                "volume": [1000.0, 1000.0],
            }
        ).to_parquet(daily_dir / "603259.parquet", index=False)
        pd.DataFrame(
            {
                "code": ["603259"],
                "market": ["sh"],
                "name": ["药明康德"],
                "date": [dates[-1]],
                "qfq_close": [100.0],
                "final_signal": [False],
                "signal_source": [""],
                "signal_score": [0.0],
            }
        ).to_parquet(analysis_dir / "latest_signals.parquet", index=False)
        pd.DataFrame(
            {
                "code": ["603259", "603259"],
                "date": dates,
                "qfq_close": [100.0, 100.0],
                "rps_30": [90.0, 90.0],
                "rps_50": [90.0, 90.0],
                "rps_120": [90.0, 90.0],
                "rps_250": [90.0, 90.0],
                "turnover_rate": [1.0, 1.0],
            }
        ).to_parquet(analysis_dir / "stock_daily_factors.parquet", index=False)
        quote = pd.Series(
            {
                "code": "603259",
                "market": "sh",
                "realtime_price": 120.0,
                "realtime_prev_close": 100.0,
                "realtime_open": 110.0,
                "realtime_high": 121.0,
                "realtime_low": 109.0,
                "realtime_change": 20.0,
                "realtime_change_pct": 20.0,
                "realtime_volume": 500_000.0,
                "realtime_amount": 6_000_000_000.0,
                "realtime_turnover_rate": 2.0,
                "realtime_snapshot_at": pd.Timestamp("2026-07-14 13:30:00"),
                "realtime_snapshot": "2026-07-14 13:30:00",
                "realtime_fetched_at": "2026-07-14 13:30:01",
                "realtime_source": "tencent",
                "realtime_active": True,
            }
        )

        store = app.DataStore()
        with patch.object(app, "DATA_DIR", data_dir), patch.object(store, "realtime_quote_for_code", return_value=quote):
            result = store.chart("603259", anchors=["2026-07-13"], limit=0)

        last = result["rows"][-1]
        expected_avwap = (10_000_000.0 + 6_000_000_000.0) / ((1000.0 + 500_000.0) * 100)
        self.assertEqual(last["date"], "2026-07-14")
        self.assertTrue(last["is_realtime"])
        self.assertEqual(last["volume"], 500_000.0)
        self.assertAlmostEqual(last["avwap_1"], expected_avwap)

    def test_chart_marks_latest_200_bar_high_to_following_low_drawdown(self) -> None:
        data_dir = Path.cwd() / ".test_tmp" / "app_chart_hhv200_drawdown"
        daily_dir = data_dir / "daily_qfq"
        analysis_dir = data_dir / "analysis"
        daily_dir.mkdir(parents=True, exist_ok=True)
        analysis_dir.mkdir(parents=True, exist_ok=True)
        dates = pd.date_range("2026-01-01", periods=40, freq="B")
        highs = [50.0] * len(dates)
        lows = [45.0] * len(dates)
        closes = [48.0] * len(dates)
        highs[10] = 100.0
        for index in range(10, len(dates)):
            lows[index] = 85.0
        lows[5] = 30.0
        lows[24] = 80.0
        lows[28] = 80.0
        closes[10] = 95.0
        closes[24] = 82.0
        closes[28] = 83.0

        pd.DataFrame(
            {
                "code": ["000001"] * len(dates),
                "market": ["sz"] * len(dates),
                "date": dates,
                "raw_open": closes,
                "raw_high": highs,
                "raw_low": lows,
                "raw_close": closes,
                "qfq_open": closes,
                "qfq_high": highs,
                "qfq_low": lows,
                "qfq_close": closes,
                "amount": [1000.0] * len(dates),
                "volume": [100.0] * len(dates),
                "turnover_rate": [1.0] * len(dates),
            }
        ).to_parquet(daily_dir / "000001.parquet", index=False)
        pd.DataFrame(
            {
                "code": ["000001"],
                "market": ["sz"],
                "name": ["Alpha"],
                "date": [dates[-1]],
                "qfq_close": [closes[-1]],
            }
        ).to_parquet(analysis_dir / "latest_signals.parquet", index=False)
        pd.DataFrame(
            {
                "code": ["000001"] * len(dates),
                "date": dates,
                "qfq_close": closes,
                "rps_30": [90.0] * len(dates),
                "rps_50": [91.0] * len(dates),
                "rps_120": [92.0] * len(dates),
                "rps_250": [93.0] * len(dates),
            }
        ).to_parquet(analysis_dir / "stock_daily_factors.parquet", index=False)

        store = app.DataStore()
        with patch.object(app, "DATA_DIR", data_dir):
            result = store.chart("000001", limit=0)

        marked = [row for row in result["rows"] if row.get("hhv200_drawdown_pct") is not None]
        self.assertEqual(len(marked), 1)
        self.assertEqual(marked[0]["date"], dates[28].date().isoformat())
        self.assertAlmostEqual(marked[0]["hhv200_drawdown_pct"], -20.0)

    def test_chart_marks_first_low44_surge_over_threshold_on_daily_bars(self) -> None:
        data_dir = Path.cwd() / ".test_tmp" / "app_chart_low44_surge"
        daily_dir = data_dir / "daily_qfq"
        analysis_dir = data_dir / "analysis"
        daily_dir.mkdir(parents=True, exist_ok=True)
        analysis_dir.mkdir(parents=True, exist_ok=True)
        dates = pd.date_range("2026-01-01", periods=60, freq="B")
        closes = [12.0] * len(dates)
        highs = [13.0] * len(dates)
        lows = [11.0] * len(dates)
        lows[5] = 10.0
        closes[20] = 19.4
        closes[21] = 20.0
        closes[22] = 21.0
        closes[50] = 21.0

        pd.DataFrame(
            {
                "code": ["000001"] * len(dates),
                "market": ["sz"] * len(dates),
                "date": dates,
                "raw_open": closes,
                "raw_high": highs,
                "raw_low": lows,
                "raw_close": closes,
                "qfq_open": closes,
                "qfq_high": highs,
                "qfq_low": lows,
                "qfq_close": closes,
                "amount": [1000.0] * len(dates),
                "volume": [100.0] * len(dates),
                "turnover_rate": [1.0] * len(dates),
            }
        ).to_parquet(daily_dir / "000001.parquet", index=False)
        pd.DataFrame(
            {
                "code": ["000001"],
                "market": ["sz"],
                "name": ["Alpha"],
                "date": [dates[-1]],
                "qfq_close": [closes[-1]],
            }
        ).to_parquet(analysis_dir / "latest_signals.parquet", index=False)
        pd.DataFrame(
            {
                "code": ["000001"] * len(dates),
                "date": dates,
                "qfq_close": closes,
                "rps_30": [90.0] * len(dates),
                "rps_50": [91.0] * len(dates),
                "rps_120": [92.0] * len(dates),
                "rps_250": [93.0] * len(dates),
            }
        ).to_parquet(analysis_dir / "stock_daily_factors.parquet", index=False)

        store = app.DataStore()
        with patch.object(app, "DATA_DIR", data_dir):
            daily = store.chart("000001", limit=0, frequency="daily")
            weekly = store.chart("000001", limit=0, frequency="weekly")

        marked = [row for row in daily["rows"] if row.get("low44_surge_pct") is not None]
        self.assertEqual([row["date"] for row in marked], [dates[21].date().isoformat()])
        self.assertAlmostEqual(marked[0]["low44_surge_pct"], 100.0)
        self.assertNotIn("low44_surge_pct", weekly["rows"][-1])

    def test_report_html_chart_links_include_return_source(self) -> None:
        report_root = Path.cwd() / ".test_tmp" / "report_link_rewrite"
        report_root.mkdir(parents=True, exist_ok=True)
        report = report_root / "report.html"
        report.write_text(
            '<a class="stock-link" href="/chart.html?code=688082&amp;watchlist=final">盛美上海</a>',
            encoding="utf-8",
        )

        html = app._report_html_with_return_links(report, "profile-industry")

        self.assertIn("returnView=sector-analysis", html)
        self.assertIn("returnReport=profile-industry", html)
        self.assertIn("code=688082&amp;watchlist=final", html)

    def test_report_html_rewrites_relative_image_sources_to_report_assets(self) -> None:
        report_root = Path.cwd() / ".test_tmp" / "report_image_rewrite"
        report_root.mkdir(parents=True, exist_ok=True)
        report = report_root / "report.html"
        report.write_text(
            '<img class="chart" src="status_distribution.png" alt="status">',
            encoding="utf-8",
        )

        html = app._report_html_with_return_links(report, "market-decision")

        self.assertIn('src="/reports/market-decision/assets/status_distribution.png"', html)

    def test_market_health_report_rewrites_relative_image_source(self) -> None:
        report_root = Path.cwd() / ".test_tmp" / "market_health_asset_rewrite"
        report_root.mkdir(parents=True, exist_ok=True)
        report = report_root / "report.html"
        report.write_text("<img src='05_index_breadth_overlay.png'>", encoding="utf-8")

        html = app._report_html_with_return_links(report, "market-health")

        self.assertIn("src='/reports/market-health/assets/05_index_breadth_overlay.png'", html)

    def test_market_health_report_preserves_index_kline_return_link(self) -> None:
        report_root = Path.cwd() / ".test_tmp" / "market_health_kline_link"
        report_root.mkdir(parents=True, exist_ok=True)
        report = report_root / "report.html"
        link = (
            "<a href='/chart.html?code=000300&amp;asset=index"
            "&amp;returnView=index-strength' target='_top'>K线</a>"
        )
        report.write_text(link, encoding="utf-8")

        html = app._report_html_with_return_links(report, "market-health")

        self.assertEqual(html, link)

    def test_report_asset_path_uses_latest_report_directory(self) -> None:
        report_root = Path.cwd() / ".test_tmp" / "report_assets"
        report_dir = report_root / "2026-06-24_report"
        report_dir.mkdir(parents=True, exist_ok=True)
        report = report_dir / "A股市场与板块决策报告_2026-06-24.html"
        asset = report_dir / "status_distribution.png"
        report.write_text("report", encoding="utf-8")
        asset.write_bytes(b"png")

        with patch.object(app, "MARKET_DECISION_DIR", report_root):
            self.assertEqual(app._report_asset_path("market-decision", "status_distribution.png"), asset)
            self.assertIsNone(app._report_asset_path("market-decision", "../status_distribution.png"))

    def test_report_html_does_not_duplicate_return_source(self) -> None:
        report_root = Path.cwd() / ".test_tmp" / "report_link_rewrite_existing"
        report_root.mkdir(parents=True, exist_ok=True)
        report = report_root / "report.html"
        report.write_text(
            (
                '<a href="/chart.html?code=688082&amp;watchlist=final'
                '&amp;returnView=sector-analysis&amp;returnReport=market-decision">盛美上海</a>'
            ),
            encoding="utf-8",
        )

        html = app._report_html_with_return_links(report, "market-decision")

        self.assertEqual(html.count("returnView=sector-analysis"), 1)
        self.assertEqual(html.count("returnReport=market-decision"), 1)

    def test_index_strength_returns_latest_daily_and_20_day_changes(self) -> None:
        data_dir = Path.cwd() / ".test_tmp" / "app_index_strength"
        market_dir = data_dir / "market"
        index_daily_dir = market_dir / "index_daily"
        index_daily_dir.mkdir(parents=True, exist_ok=True)
        dates = pd.date_range("2026-06-01", periods=21, freq="B")
        closes = [100.0 + index for index in range(len(dates))]
        pd.DataFrame(
            {
                "code": ["000852"],
                "market": ["sh"],
                "name": ["中证1000"],
                "segment": ["small_micro"],
                "role": ["小盘"],
            }
        ).to_parquet(market_dir / "index_universe.parquet", index=False)
        pd.DataFrame(
            {
                "index_code": ["000852"] * len(dates),
                "market": ["sh"] * len(dates),
                "index_name": ["中证1000"] * len(dates),
                "segment": ["small_micro"] * len(dates),
                "role": ["小盘"] * len(dates),
                "date": dates,
                "open": closes,
                "high": [value + 1.0 for value in closes],
                "low": [value - 1.0 for value in closes],
                "close": closes,
                "amount": [1000.0] * len(dates),
                "volume": [100.0] * len(dates),
                "source": ["tdx_local"] * len(dates),
            }
        ).to_parquet(index_daily_dir / "000852.parquet", index=False)

        store = app.DataStore()
        with patch.object(app, "DATA_DIR", data_dir):
            result = store.index_strength()

        self.assertEqual(result["latest_date"], dates[-1].date().isoformat())
        self.assertEqual(result["count"], 1)
        row = result["rows"][0]
        self.assertEqual(row["code"], "000852")
        self.assertEqual(row["name"], "中证1000")
        self.assertAlmostEqual(row["day_change_pct"], closes[-1] / closes[-2] * 100 - 100)
        self.assertAlmostEqual(row["ret20_pct"], 20.0)
        self.assertEqual(row["base20_date"], dates[0].date().isoformat())

    def test_chart_can_return_index_kline_with_asset_parameter(self) -> None:
        data_dir = Path.cwd() / ".test_tmp" / "app_index_chart"
        market_dir = data_dir / "market"
        index_daily_dir = market_dir / "index_daily"
        index_daily_dir.mkdir(parents=True, exist_ok=True)
        dates = pd.date_range("2026-06-01", periods=30, freq="B")
        closes = [3000.0 + index * 10.0 for index in range(len(dates))]
        pd.DataFrame(
            {
                "code": ["000001"],
                "market": ["sh"],
                "name": ["上证指数"],
                "segment": ["broad"],
                "role": ["上海全市场"],
            }
        ).to_parquet(market_dir / "index_universe.parquet", index=False)
        pd.DataFrame(
            {
                "index_code": ["000001"] * len(dates),
                "market": ["sh"] * len(dates),
                "index_name": ["上证指数"] * len(dates),
                "segment": ["broad"] * len(dates),
                "role": ["上海全市场"] * len(dates),
                "date": dates,
                "open": closes,
                "high": [value + 12.0 for value in closes],
                "low": [value - 12.0 for value in closes],
                "close": closes,
                "amount": [10000.0] * len(dates),
                "volume": [1000.0] * len(dates),
                "source": ["tdx_local"] * len(dates),
            }
        ).to_parquet(index_daily_dir / "000001.parquet", index=False)

        store = app.DataStore()
        with patch.object(app, "DATA_DIR", data_dir):
            result = store.chart("000001", limit=0, asset="index")

        self.assertEqual(result["stock"]["asset_type"], "index")
        self.assertEqual(result["stock"]["name"], "上证指数")
        self.assertEqual(result["stock"]["source"], "tdx_local")
        self.assertAlmostEqual(result["stock"]["change_pct"], closes[-1] / closes[-2] * 100 - 100)
        self.assertAlmostEqual(result["stock"]["ret20_pct"], closes[-1] / closes[-21] * 100 - 100)
        self.assertEqual(result["rows"][-1]["qfq_close"], closes[-1])
        self.assertIn("ema9", result["rows"][-1])

    def test_factors_cache_reloads_when_parquet_changes(self) -> None:
        data_dir = Path.cwd() / ".test_tmp" / "app_datastore_cache"
        analysis_dir = data_dir / "analysis"
        analysis_dir.mkdir(parents=True, exist_ok=True)
        factor_path = analysis_dir / "stock_daily_factors.parquet"

        pd.DataFrame(
            {
                "code": ["1"],
                "date": [pd.Timestamp("2026-06-23")],
                "rps_30": [80.0],
                "rps_50": [81.0],
                "rps_120": [82.0],
                "rps_250": [83.0],
            }
        ).to_parquet(factor_path, index=False)

        store = app.DataStore()
        with patch.object(app, "DATA_DIR", data_dir):
            first = store.factors()
            self.assertEqual(first.iloc[0]["date"].isoformat(), "2026-06-23")
            self.assertEqual(first.iloc[0]["rps_30"], 80.0)

            time.sleep(0.02)
            pd.DataFrame(
                {
                    "code": ["1"],
                    "date": [pd.Timestamp("2026-06-24")],
                    "rps_30": [95.0],
                    "rps_50": [96.0],
                    "rps_120": [97.0],
                    "rps_250": [98.0],
                }
            ).to_parquet(factor_path, index=False)

            second = store.factors()
            self.assertEqual(second.iloc[0]["date"].isoformat(), "2026-06-24")
            self.assertEqual(second.iloc[0]["rps_30"], 95.0)

    def test_latest_signals_uses_factor_table_for_previous_close(self) -> None:
        data_dir = Path.cwd() / ".test_tmp" / "app_latest_signals"
        analysis_dir = data_dir / "analysis"
        analysis_dir.mkdir(parents=True, exist_ok=True)
        latest_path = analysis_dir / "latest_signals.parquet"
        factor_path = analysis_dir / "stock_daily_factors.parquet"

        pd.DataFrame(
            {
                "code": ["1", "2"],
                "market": ["sz", "sh"],
                "name": ["Alpha", "Beta"],
                "date": [pd.Timestamp("2026-06-26"), pd.Timestamp("2026-06-26")],
                "qfq_close": [11.0, 18.0],
                "final_signal": [True, False],
            }
        ).to_parquet(latest_path, index=False)
        pd.DataFrame(
            {
                "code": ["000001", "000002", "000001", "000002"],
                "date": [
                    pd.Timestamp("2026-06-25"),
                    pd.Timestamp("2026-06-25"),
                    pd.Timestamp("2026-06-26"),
                    pd.Timestamp("2026-06-26"),
                ],
                "qfq_close": [10.0, 20.0, 11.0, 18.0],
            }
        ).to_parquet(factor_path, index=False)

        store = app.DataStore()
        with patch.object(app, "DATA_DIR", data_dir):
            rows = store.latest_signals().sort_values("code").reset_index(drop=True)

        self.assertEqual(rows.loc[0, "prev_qfq_close"], 10.0)
        self.assertEqual(rows.loc[1, "prev_qfq_close"], 20.0)
        self.assertAlmostEqual(rows.loc[0, "change_pct"], 10.0)
        self.assertAlmostEqual(rows.loc[1, "change_pct"], -10.0)


if __name__ == "__main__":
    unittest.main()
