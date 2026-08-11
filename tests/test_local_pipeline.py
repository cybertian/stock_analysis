from __future__ import annotations

import os
from pathlib import Path
import unittest
from unittest.mock import patch
from uuid import uuid4

import pandas as pd

from src import analysis_pipeline, pipeline
from src.analysis_pipeline import (
    AnalysisConfig,
    _add_group_factors,
    _add_signal_group,
    _rps_from_return,
    attach_base_stock_flags,
)
from src.day_reader import DAY_RECORD, read_day_file, read_day_file_from
from src.financial_reader import latest_share_capital
from src.gbbq_reader import read_gbbq, xdxr_events_for_code
from src.group_analysis import RPS_WINDOWS, build_group_factors
from src.group_pipeline import (
    _prepare_group_daily,
    build_board_members,
    group_universe,
    mapping_is_stale,
    read_board_universe,
    read_etf_universe,
    read_supplemental_universe,
)
from src.pipeline import build_stock, refresh_stock_incremental, relevant_events
from src.qfq import apply_qfq
from src.tdx_paths import DEFAULT_TDX_DIR, gbbq_path, tdx_day_dir
from src.tnf_reader import stock_names_frame
from src.universe import StockFile, is_a_share_code, universe_frame


class LocalPipelineTest(unittest.TestCase):
    @staticmethod
    def _test_path(suffix: str) -> Path:
        return Path(".test_tmp") / f"{uuid4().hex}_{suffix}"

    @staticmethod
    def _write_day_records(path: Path, records: list[tuple[int, int, int, int, int, float, int, int]]) -> None:
        path.write_bytes(b"".join(DAY_RECORD.pack(*record) for record in records))

    def test_a_share_prefix_rules(self) -> None:
        self.assertTrue(is_a_share_code("sh", "600036"))
        self.assertTrue(is_a_share_code("sh", "688001"))
        self.assertFalse(is_a_share_code("sh", "900901"))
        self.assertTrue(is_a_share_code("sz", "000001"))
        self.assertTrue(is_a_share_code("sz", "302132"))
        self.assertFalse(is_a_share_code("sz", "200001"))

    def test_600036_local_qfq_smoke(self) -> None:
        tdxdir = DEFAULT_TDX_DIR
        day_file = tdx_day_dir(tdxdir, "sh") / "sh600036.day"
        self.assertTrue(day_file.exists())
        raw = read_day_file(day_file)
        self.assertFalse(raw.empty)
        self.assertGreaterEqual(raw["date"].min().year, 2010)

        gbbq = read_gbbq(gbbq_path(tdxdir))
        events = xdxr_events_for_code(gbbq, "600036")
        self.assertFalse(events.empty)
        self.assertTrue((events["date"].dt.year >= 2024).any())

        qfq = apply_qfq(raw, events)
        self.assertFalse(qfq.empty)
        self.assertTrue({"qfq_open", "qfq_high", "qfq_low", "qfq_close"}.issubset(qfq.columns))
        self.assertTrue((qfq["qfq_high"] >= qfq["qfq_low"]).all())

    def test_universe_has_expected_scale(self) -> None:
        universe = universe_frame(Path("C:/new_tdx"))
        self.assertGreaterEqual(len(universe), 5000)
        self.assertTrue({"600036", "000001", "302132"}.issubset(set(universe["code"])))
        self.assertIn("name", universe.columns)
        self.assertGreaterEqual(int(universe["name"].notna().sum()), 5200)

    def test_tnf_names_smoke(self) -> None:
        names = stock_names_frame(DEFAULT_TDX_DIR)
        indexed = names.set_index(["market", "code"])
        self.assertEqual(indexed.loc[("sh", "600036"), "name"], "招商银行")
        self.assertEqual(indexed.loc[("sz", "000001"), "name"], "平安银行")
        self.assertEqual(indexed.loc[("sz", "302132"), "name"], "中航成飞")

    def test_group_universe_smoke(self) -> None:
        boards = read_board_universe(DEFAULT_TDX_DIR)
        etfs = read_etf_universe(DEFAULT_TDX_DIR)
        supplemental = read_supplemental_universe(DEFAULT_TDX_DIR)
        groups = group_universe(DEFAULT_TDX_DIR)
        self.assertEqual(len(boards), 415)
        self.assertEqual(len(etfs), 59)
        self.assertEqual(len(supplemental), 14)
        self.assertEqual(len(groups), 488)
        self.assertTrue(
            {"000688", "399006", "881241", "899050", "512690", "159928"}.issubset(
                set(groups["group_code"])
            )
        )
        self.assertFalse(groups["group_type"].eq("style").any())
        self.assertNotIn("880701", set(groups["group_code"]))

    def test_board_members_smoke(self) -> None:
        groups = group_universe(DEFAULT_TDX_DIR)
        subset = groups[groups["group_code"].isin(["880381", "880564"])]
        members = build_board_members(subset, DEFAULT_TDX_DIR)
        self.assertGreaterEqual(len(members[members["group_code"] == "880381"]), 15)
        self.assertGreaterEqual(len(members[members["group_code"] == "880564"]), 40)
        self.assertIn("600519", set(members["component_code"]))

    def test_latest_share_capital_smoke(self) -> None:
        capital = latest_share_capital(DEFAULT_TDX_DIR)
        indexed = capital.set_index("code")
        self.assertIn("600036", indexed.index)
        self.assertGreater(indexed.loc["600036", "total_shares"], 20_000_000_000)
        self.assertGreater(indexed.loc["600036", "float_shares"], 20_000_000_000)
        self.assertAlmostEqual(
            indexed.loc["600036", "capital_hands"],
            indexed.loc["600036", "float_shares"] / 100,
        )

    def test_rps_cross_section_scale(self) -> None:
        df = pd.DataFrame(
            {
                "date": pd.to_datetime(["2026-01-01"] * 3),
                "ret_50": [0.10, -0.05, 0.30],
            }
        )
        rps = _rps_from_return(df, "ret_50")
        self.assertEqual(list(rps), [50.5, 1.0, 100.0])

    def test_stock_factors_include_20_day_return(self) -> None:
        dates = pd.bdate_range("2026-01-01", periods=21)
        close = pd.Series(range(100, 121), dtype=float)
        stock = pd.DataFrame(
            {
                "date": dates,
                "qfq_close": close,
                "qfq_high": close + 1.0,
                "qfq_low": close - 1.0,
            }
        )

        factors = _add_group_factors(stock)

        self.assertIn("ret_20", factors.columns)
        self.assertAlmostEqual(factors.iloc[-1]["ret_20"], 0.20)

    def test_qsxg_accepts_rps20_for_primary_and_alt_breakout(self) -> None:
        dates = pd.bdate_range("2026-01-01", periods=10)

        def signal_input(*, rps50: float, rps20: float, adr_pass: bool) -> pd.DataFrame:
            close = pd.Series([90.0] * 9 + [101.0])
            high = pd.Series([100.0] * 9 + [102.0])
            return pd.DataFrame(
                {
                    "date": dates,
                    "qfq_close": close,
                    "qfq_high": high,
                    "qfq_low": close - 2.0,
                    "h250": pd.Series([100.0] * 9 + [102.0]),
                    "hc250": pd.Series([90.0] * 9 + [101.0]),
                    "cap_rt": True,
                    "low_hsl": True,
                    "dd_120": 0.10,
                    "dd_20": 0.10,
                    "hhv_high_120_bars": 0.0,
                    "hhv_high_20_bars": 0.0,
                    "rps_20": rps20,
                    "rps_30": 90.0,
                    "rps_50": rps50,
                    "rps_120": 98.0,
                    "rps_250": 98.0,
                    "ma20": 80.0,
                    "ma200": 80.0,
                    "ma250": 80.0,
                    "adr5": 4.0 if adr_pass else 6.0,
                    "adr10": 5.0,
                    "adr20": 5.0,
                }
            )

        primary = _add_signal_group(signal_input(rps50=92.0, rps20=97.0, adr_pass=True))
        alternate = _add_signal_group(signal_input(rps50=85.0, rps20=96.0, adr_pass=False))

        self.assertTrue(bool(primary.iloc[-1]["recent_rps_ok"]))
        self.assertTrue(bool(primary.iloc[-1]["qsxg_final"]))
        self.assertTrue(bool(alternate.iloc[-1]["recent_alt_breakout"]))
        self.assertTrue(bool(alternate.iloc[-1]["adr_filter"]))
        self.assertTrue(bool(alternate.iloc[-1]["qsxg_final"]))

    def test_qsxg_alt_breakout_uses_new_high_within_four_days(self) -> None:
        dates = pd.bdate_range("2026-01-01", periods=6)
        close = pd.Series([90.0, 101.0, 100.0, 99.0, 98.0, 97.0])
        high = pd.Series([100.0, 102.0, 101.0, 100.0, 99.0, 98.0])
        stock = pd.DataFrame(
            {
                "date": dates,
                "qfq_close": close,
                "qfq_high": high,
                "qfq_low": close - 2.0,
                "h250": pd.Series([100.0, 102.0, 102.0, 102.0, 102.0, 102.0]),
                "hc250": close.cummax(),
                "cap_rt": True,
                "low_hsl": True,
                "dd_120": 0.10,
                "dd_20": 0.10,
                "hhv_high_120_bars": 0.0,
                "hhv_high_20_bars": 0.0,
                "rps_20": 95.01,
                "rps_30": 93.0,
                "rps_50": 85.0,
                "rps_120": 98.0,
                "rps_250": 98.0,
                "ma20": 80.0,
                "ma200": 80.0,
                "ma250": 80.0,
                "adr5": 6.0,
                "adr10": 5.0,
                "adr20": 5.0,
            }
        )

        signals = _add_signal_group(stock)

        self.assertTrue(bool(signals.iloc[4]["recent_alt_breakout"]))
        self.assertFalse(bool(signals.iloc[5]["recent_alt_breakout"]))

    def test_qsxg_alt_breakout_enforces_new_rps_thresholds(self) -> None:
        dates = pd.bdate_range("2026-01-01", periods=2)

        def is_alt(*, rps50: float, rps30: float, rps20: float) -> bool:
            stock = pd.DataFrame(
                {
                    "date": dates,
                    "qfq_close": [90.0, 101.0],
                    "qfq_high": [100.0, 102.0],
                    "qfq_low": [88.0, 99.0],
                    "h250": [100.0, 102.0],
                    "hc250": [90.0, 101.0],
                    "cap_rt": True,
                    "low_hsl": True,
                    "dd_120": 0.10,
                    "dd_20": 0.10,
                    "hhv_high_120_bars": 0.0,
                    "hhv_high_20_bars": 0.0,
                    "rps_20": rps20,
                    "rps_30": rps30,
                    "rps_50": rps50,
                    "rps_120": 98.0,
                    "rps_250": 98.0,
                    "ma20": 80.0,
                    "ma200": 80.0,
                    "ma250": 80.0,
                    "adr5": 6.0,
                    "adr10": 5.0,
                    "adr20": 5.0,
                }
            )
            return bool(_add_signal_group(stock).iloc[-1]["recent_alt_breakout"])

        self.assertFalse(is_alt(rps50=84.99, rps30=94.0, rps20=96.0))
        self.assertFalse(is_alt(rps50=85.0, rps30=93.0, rps20=95.0))
        self.assertTrue(is_alt(rps50=85.0, rps30=93.01, rps20=95.0))
        self.assertTrue(is_alt(rps50=85.0, rps30=93.0, rps20=95.01))

    def test_final_signal_requires_base_stock(self) -> None:
        class FakeAnalysisDir:
            def __truediv__(self, _name: str) -> object:
                class FakeBasePath:
                    def exists(self) -> bool:
                        return True

                return FakeBasePath()

        signals = pd.DataFrame(
            {
                "code": ["000001", "000002", "000003", "000004"],
                "qsxg_final": [True, False, True, False],
                "mrgc_watch_final": [False, True, False, False],
                "final_signal": [True, True, True, False],
            }
        )
        base = pd.DataFrame({"code": ["000001", "000002"], "base_reason": ["MANUAL", "MANUAL"]})
        with patch("src.analysis_pipeline.ANALYSIS_DIR", FakeAnalysisDir()):
            with patch("src.analysis_pipeline.pd.read_parquet", return_value=base):
                out = attach_base_stock_flags(signals)

        self.assertEqual(list(out["is_base_stock"]), [True, True, False, False])
        self.assertEqual(list(out["final_signal"]), [True, True, False, False])

    def test_future_xdxr_events_are_not_relevant_yet(self) -> None:
        events = pd.DataFrame(
            {
                "code": ["688625", "688625"],
                "date": pd.to_datetime(["2026-06-03", "2026-06-04"]),
                "category": [1, 1],
                "fenhong": [1.0, 0.0],
                "peigujia": [0.0, 0.0],
                "songzhuangu": [0.0, 4.0],
                "peigu": [0.0, 0.0],
            }
        )

        filtered = relevant_events(events, "2010-01-01", pd.Timestamp("2026-06-03"))

        self.assertEqual(len(filtered), 1)
        self.assertEqual(filtered.iloc[0]["date"], pd.Timestamp("2026-06-03"))

    def test_read_day_file_from_includes_boundary_date(self) -> None:
        path = self._test_path("sample.day")
        try:
            self._write_day_records(
                path,
                [
                    (20260610, 1000, 1100, 900, 1050, 1000.0, 10000, 0),
                    (20260611, 1050, 1200, 1000, 1150, 2000.0, 20000, 0),
                ],
            )

            out = read_day_file_from(path, pd.Timestamp("2026-06-11"))
        finally:
            path.unlink(missing_ok=True)

        self.assertEqual(len(out), 1)
        self.assertEqual(out.iloc[0]["date"], pd.Timestamp("2026-06-11"))
        self.assertEqual(out.iloc[0]["raw_close"], 11.5)

    def test_stock_incremental_replaces_same_day_snapshot(self) -> None:
        empty_gbbq = pd.DataFrame(
            columns=["code", "date", "category", "fenhong", "peigujia", "songzhuangu", "peigu"]
        )
        root = Path(".test_tmp")
        day_path = self._test_path("sh600036.day")
        parquet_path = self._test_path("600036.parquet")
        gbbq_file = self._test_path("gbbq")
        try:
            gbbq_file.write_bytes(b"")
            midday = [
                (20260610, 1000, 1100, 900, 1050, 1000.0, 10000, 0),
                (20260611, 1050, 1180, 1030, 1100, 1500.0, 15000, 0),
            ]
            close = [
                midday[0],
                (20260611, 1050, 1250, 1020, 1230, 3000.0, 30000, 0),
            ]
            self._write_day_records(day_path, midday)
            with patch("src.pipeline.gbbq_path", return_value=gbbq_file):
                existing = build_stock("600036", "sh", day_path, empty_gbbq, tdxdir=root)
                existing.to_parquet(parquet_path, index=False)
                self._write_day_records(day_path, close)

            with patch("src.pipeline.stock_parquet_path", return_value=parquet_path), patch(
                "src.pipeline.gbbq_path", return_value=gbbq_file
            ):
                result = refresh_stock_incremental(
                    "600036",
                    "sh",
                    day_path,
                    empty_gbbq,
                    tdxdir=root,
                    state_row=pd.Series(
                        {
                            "last_date": pd.Timestamp("2026-06-11"),
                            "qfq_event_hash": "no-events",
                            "rows": 2,
                        }
                    ),
                )

            refreshed = pd.read_parquet(parquet_path)
        finally:
            day_path.unlink(missing_ok=True)
            parquet_path.unlink(missing_ok=True)
            gbbq_file.unlink(missing_ok=True)

        self.assertEqual(result["action"], "replace_last")
        self.assertEqual(result["new_rows"], 0)
        self.assertEqual(result["updated_rows"], 1)
        self.assertEqual(len(refreshed), 2)
        self.assertEqual(refreshed.iloc[-1]["raw_close"], 12.3)
        self.assertEqual(refreshed.iloc[-1]["volume"], 300.0)

    def test_analysis_incremental_replaces_latest_date(self) -> None:
        paths = [self._test_path(name) for name in (
            "factors.parquet",
            "signals.parquet",
            "latest_factors.parquet",
            "latest_signals.parquet",
            "summary.parquet",
        )]
        factors_path, signals_path, latest_factors_path, latest_signals_path, summary_path = paths
        try:
            dates = pd.to_datetime(["2026-06-10", "2026-06-11"])
            existing_factors = pd.DataFrame({"code": ["000001", "000001"], "date": dates, "value": [1.0, 2.0]})
            existing_signals = existing_factors.assign(is_base_stock=False, final_signal=False)
            existing_factors.to_parquet(factors_path, index=False)
            existing_signals.to_parquet(signals_path, index=False)
            recalculated = existing_factors.copy()
            recalculated.loc[recalculated["date"] == pd.Timestamp("2026-06-11"), "value"] = 9.0

            def fake_build_signals(factors: pd.DataFrame) -> pd.DataFrame:
                return factors.assign(is_base_stock=False, final_signal=False)

            patches = [
                patch.object(analysis_pipeline, "FACTORS_PATH", factors_path),
                patch.object(analysis_pipeline, "SIGNALS_PATH", signals_path),
                patch.object(analysis_pipeline, "LATEST_FACTORS_PATH", latest_factors_path),
                patch.object(analysis_pipeline, "LATEST_SIGNALS_PATH", latest_signals_path),
                patch.object(analysis_pipeline, "SUMMARY_PATH", summary_path),
                patch.object(analysis_pipeline, "latest_source_daily_date", return_value=pd.Timestamp("2026-06-11")),
                patch.object(analysis_pipeline, "_latest_source_daily_mtime", return_value=factors_path.stat().st_mtime + 1),
                patch.object(analysis_pipeline, "build_factors", return_value=recalculated),
                patch.object(analysis_pipeline, "build_signals", side_effect=fake_build_signals),
                patch.object(analysis_pipeline, "attach_base_stock_flags", side_effect=lambda df: df),
            ]
            for active_patch in patches:
                active_patch.start()
            try:
                summary = analysis_pipeline._build_incremental_analysis_dataset(AnalysisConfig(store_days=200))
            finally:
                for active_patch in reversed(patches):
                    active_patch.stop()
            refreshed = pd.read_parquet(factors_path)
        finally:
            for path in paths:
                path.unlink(missing_ok=True)

        self.assertEqual(summary["refresh_mode"], "incremental_replace_latest")
        self.assertEqual(len(refreshed), 2)
        self.assertEqual(refreshed.iloc[-1]["value"], 9.0)

    def test_incremental_refresh_updates_stock_universe_metadata(self) -> None:
        tmpdir = self._test_path("metadata_refresh")
        metadata_dir = tmpdir / "metadata"
        metadata_dir.mkdir(parents=True, exist_ok=True)
        universe = pd.DataFrame(
            {
                "code": ["000001", "301583"],
                "market": ["sz", "sz"],
                "name": ["平安银行", "N托伦斯"],
                "day_file": ["C:/new_tdx/vipdoc/sz/lday/sz000001.day", "C:/new_tdx/vipdoc/sz/lday/sz301583.day"],
                "name_source": ["test", "test"],
            }
        )
        stocks = [
            StockFile(code="000001", market="sz", day_file=Path("sz000001.day")),
            StockFile(code="301583", market="sz", day_file=Path("sz301583.day")),
        ]
        try:
            patches = [
                patch.object(pipeline, "METADATA_DIR", metadata_dir),
                patch.object(pipeline, "ensure_data_dirs", side_effect=lambda: metadata_dir.mkdir(parents=True, exist_ok=True)),
                patch.object(pipeline, "universe_frame", return_value=universe),
                patch.object(pipeline, "load_gbbq_cached", return_value=pd.DataFrame()),
                patch.object(pipeline, "scan_stock_files", return_value=stocks),
                patch.object(pipeline, "load_daily_qfq_state", return_value=pd.DataFrame()),
                patch.object(pipeline, "update_daily_qfq_state", return_value=pd.DataFrame()),
                patch.object(
                    pipeline,
                    "refresh_stock_incremental",
                    side_effect=lambda **kwargs: {
                        "code": kwargs["code"],
                        "market": kwargs["market"],
                        "rows": 1,
                        "new_rows": 0,
                        "action": "no_change",
                        "status": "ok",
                    },
                ),
            ]
            for active_patch in patches:
                active_patch.start()
            try:
                summary = pipeline.refresh_all_incremental()
            finally:
                for active_patch in reversed(patches):
                    active_patch.stop()
            stored = pd.read_parquet(metadata_dir / "stock_universe.parquet")
        finally:
            for child in metadata_dir.glob("*"):
                child.unlink(missing_ok=True)
            metadata_dir.rmdir()
            tmpdir.rmdir()

        self.assertEqual(len(summary), 2)
        self.assertEqual(list(stored["code"]), ["000001", "301583"])

    def test_mapping_is_stale_when_tdx_sources_are_newer(self) -> None:
        tmpdir = self._test_path("group_mapping_stale")
        cache_dir = tmpdir / "T0002" / "hq_cache"
        cache_dir.mkdir(parents=True, exist_ok=True)
        mapping = tmpdir / "group_members.parquet"
        source = cache_dir / "tdxhy.cfg"
        try:
            mapping.write_text("mapping", encoding="utf-8")
            source.write_text("source", encoding="utf-8")
            os.utime(mapping, (1000, 1000))
            os.utime(source, (2000, 2000))

            self.assertTrue(mapping_is_stale(mapping, days=30, tdxdir=tmpdir))
        finally:
            source.unlink(missing_ok=True)
            mapping.unlink(missing_ok=True)
            cache_dir.rmdir()
            (tmpdir / "T0002").rmdir()
            tmpdir.rmdir()

    def test_prepare_etf_daily_applies_split_qfq_event(self) -> None:
        raw = pd.DataFrame(
            {
                "date": pd.to_datetime(["2026-07-09", "2026-07-10"]),
                "raw_open": [19.40, 9.00],
                "raw_high": [19.50, 9.10],
                "raw_low": [19.30, 8.90],
                "raw_close": [19.40, 9.70],
                "amount": [1000.0, 1100.0],
                "volume": [100.0, 120.0],
            }
        )
        gbbq = pd.DataFrame(
            {
                "code": ["159516"],
                "date": pd.to_datetime(["2026-07-10"]),
                "category": [11],
                "fenhong": [0.0],
                "peigujia": [0.0],
                "songzhuangu": [2.0],
                "peigu": [0.0],
            }
        )
        group = type(
            "Group",
            (),
            {
                "group_code": "159516",
                "market": "sz",
                "group_type": "etf",
                "group_name": "半导体设备ETF国",
            },
        )()

        daily = _prepare_group_daily(raw, group, gbbq)

        self.assertEqual(float(daily.loc[0, "close"]), 0.970)
        self.assertEqual(float(daily.loc[1, "close"]), 0.970)
        self.assertEqual(daily.loc[0, "source"], "tdx_day+gbbq_qfq")
        self.assertTrue(str(daily.loc[0, "qfq_event_hash"]))

    def test_group_analysis_smoke(self) -> None:
        factors = build_group_factors()
        self.assertGreaterEqual(len(factors), 400 * 20)
        for days in RPS_WINDOWS:
            self.assertIn(f"rps_{days}", factors.columns)
        latest = factors[factors["date"] == factors["date"].max()]
        self.assertGreaterEqual(len(latest), 450)
        self.assertTrue(latest["rps_5"].dropna().between(1.0, 100.0).all())


if __name__ == "__main__":
    unittest.main()
