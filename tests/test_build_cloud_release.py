from __future__ import annotations

import shutil
import unittest
from argparse import Namespace
from pathlib import Path

import pandas as pd

from scripts.build_cloud_release import build_release


class BuildCloudReleaseTest(unittest.TestCase):
    def test_build_release_keeps_base_stock_recent_data_only(self) -> None:
        root = Path.cwd() / ".test_tmp" / "cloud_release_unit"
        shutil.rmtree(root, ignore_errors=True)
        data_dir = root / "source" / "data"
        outputs_dir = root / "source" / "outputs"
        out_dir = root / "release"
        for path in [
            data_dir / "analysis",
            data_dir / "daily_qfq",
            data_dir / "metadata",
            data_dir / "company_analysis",
            data_dir / "market" / "index_daily",
            outputs_dir / "enhanced_vcp",
            outputs_dir / "market_health" / "2026-07-01",
        ]:
            path.mkdir(parents=True, exist_ok=True)

        latest_date = pd.Timestamp("2026-07-01")
        old_date = pd.Timestamp("2022-06-30")
        recent_date = pd.Timestamp("2024-01-02")
        pd.DataFrame(
            {
                "code": ["000001", "000002"],
                "market": ["sz", "sz"],
                "name": ["Base", "Other"],
                "date": [latest_date, latest_date],
                "qfq_close": [10.0, 20.0],
                "is_base_stock": [True, False],
                "final_signal": [True, True],
            }
        ).to_parquet(data_dir / "analysis" / "latest_signals.parquet", index=False)
        pd.DataFrame(
            {
                "code": ["000001", "000001", "000002", "000002"],
                "date": [old_date, recent_date, old_date, recent_date],
                "qfq_close": [8.0, 10.0, 18.0, 20.0],
            }
        ).to_parquet(data_dir / "analysis" / "stock_daily_factors.parquet", index=False)
        pd.DataFrame(
            {
                "code": ["000001", "000001", "000002", "000002"],
                "date": [old_date, recent_date, old_date, recent_date],
                "final_signal": [False, True, False, True],
            }
        ).to_parquet(data_dir / "analysis" / "stock_daily_signals.parquet", index=False)
        for code in ["000001", "000002"]:
            pd.DataFrame(
                {
                    "code": [code, code],
                    "market": ["sz", "sz"],
                    "date": [old_date, recent_date],
                    "raw_open": [8.0, 10.0],
                    "raw_high": [9.0, 11.0],
                    "raw_low": [7.0, 9.0],
                    "raw_close": [8.0, 10.0],
                    "qfq_open": [8.0, 10.0],
                    "qfq_high": [9.0, 11.0],
                    "qfq_low": [7.0, 9.0],
                    "qfq_close": [8.0, 10.0],
                    "amount": [1000.0, 2000.0],
                    "volume": [100.0, 200.0],
                }
            ).to_parquet(data_dir / "daily_qfq" / f"{code}.parquet", index=False)
        pd.DataFrame(
            {"code": ["000001", "000002"], "name": ["Base", "Other"]}
        ).to_parquet(data_dir / "metadata" / "stock_universe.parquet", index=False)
        pd.DataFrame(
            {"code": ["000001", "000002"], "external_industry": ["A", "B"]}
        ).to_parquet(data_dir / "company_analysis" / "external_profiles_cache.parquet", index=False)
        pd.DataFrame(
            {
                "code": ["000300", "399006"],
                "market": ["sh", "sz"],
                "name": ["沪深300", "创业板指"],
                "segment": ["broad", "growth"],
                "role": ["大盘权重", "成长"],
            }
        ).to_parquet(data_dir / "market" / "index_universe.parquet", index=False)
        pd.DataFrame(
            {
                "index_code": ["000300", "000300"],
                "date": [old_date, recent_date],
                "close": [3000.0, 3300.0],
            }
        ).to_parquet(data_dir / "market" / "index_daily" / "000300.parquet", index=False)
        pd.DataFrame(
            {
                "date": [old_date, recent_date],
                "overall_health_score": [40.0, 60.0],
            }
        ).to_parquet(data_dir / "market" / "market_health_daily.parquet", index=False)
        pd.DataFrame(
            {"code": ["000001", "000002"], "rank": [1, 2]}
        ).to_csv(outputs_dir / "enhanced_vcp" / "2026-07-01_enhanced_vcp_candidates.csv", index=False)
        (outputs_dir / "market_health" / "2026-07-01" / "report.html").write_text(
            "market observation", encoding="utf-8"
        )
        (outputs_dir / "market_health" / "2026-07-01" / "05_index_breadth_overlay.png").write_bytes(b"png")

        manifest = build_release(
            Namespace(
                universe="is_base_stock",
                years=3,
                data_dir=str(data_dir.relative_to(Path.cwd())),
                outputs_dir=str(outputs_dir.relative_to(Path.cwd())),
                out=str(out_dir.relative_to(Path.cwd())),
            )
        )

        self.assertEqual(manifest["stock_count"], 1)
        self.assertEqual(manifest["daily_qfq"]["files"], 1)
        self.assertFalse((out_dir / "data" / "daily_qfq" / "000002.parquet").exists())
        daily = pd.read_parquet(out_dir / "data" / "daily_qfq" / "000001.parquet")
        self.assertEqual(daily["date"].astype(str).tolist(), ["2024-01-02"])
        latest = pd.read_parquet(out_dir / "data" / "analysis" / "latest_signals.parquet")
        self.assertEqual(latest["code"].tolist(), ["000001"])
        index_universe = pd.read_parquet(out_dir / "data" / "market" / "index_universe.parquet")
        self.assertEqual(index_universe["code"].astype(str).str.zfill(6).tolist(), ["000300", "399006"])
        index_daily = pd.read_parquet(out_dir / "data" / "market" / "index_daily" / "000300.parquet")
        self.assertEqual(index_daily["date"].astype(str).tolist(), ["2024-01-02"])
        market_health = pd.read_parquet(out_dir / "data" / "market" / "market_health_daily.parquet")
        self.assertEqual(market_health["date"].astype(str).tolist(), ["2024-01-02"])
        self.assertTrue(manifest["market_files"])
        candidates = pd.read_csv(out_dir / "outputs" / "enhanced_vcp" / "2026-07-01_enhanced_vcp_candidates.csv")
        self.assertEqual(candidates["code"].astype(str).str.zfill(6).tolist(), ["000001"])
        self.assertTrue((out_dir / "outputs" / "market_health" / "2026-07-01" / "report.html").is_file())
        self.assertTrue((out_dir / "outputs" / "market_health" / "2026-07-01" / "05_index_breadth_overlay.png").is_file())

    def test_build_release_all_universe_keeps_every_latest_stock(self) -> None:
        root = Path.cwd() / ".test_tmp" / "cloud_release_all_unit"
        shutil.rmtree(root, ignore_errors=True)
        data_dir = root / "source" / "data"
        outputs_dir = root / "source" / "outputs"
        out_dir = root / "release"
        for path in [
            data_dir / "analysis",
            data_dir / "daily_qfq",
            data_dir / "metadata",
            data_dir / "company_analysis",
            data_dir / "market" / "index_daily",
            outputs_dir / "enhanced_vcp",
        ]:
            path.mkdir(parents=True, exist_ok=True)

        latest_date = pd.Timestamp("2026-07-01")
        old_date = pd.Timestamp("2023-06-30")
        recent_date = pd.Timestamp("2025-01-02")
        pd.DataFrame(
            {
                "code": ["000001", "000002"],
                "market": ["sz", "sz"],
                "name": ["Base", "Other"],
                "date": [latest_date, latest_date],
                "qfq_close": [10.0, 20.0],
                "is_base_stock": [True, False],
                "final_signal": [True, True],
            }
        ).to_parquet(data_dir / "analysis" / "latest_signals.parquet", index=False)
        pd.DataFrame(
            {
                "code": ["000001", "000002"],
                "date": [recent_date, recent_date],
                "qfq_close": [10.0, 20.0],
            }
        ).to_parquet(data_dir / "analysis" / "stock_daily_factors.parquet", index=False)
        for code in ["000001", "000002"]:
            pd.DataFrame(
                {
                    "code": [code, code],
                    "market": ["sz", "sz"],
                    "date": [old_date, recent_date],
                    "raw_open": [8.0, 10.0],
                    "raw_high": [9.0, 11.0],
                    "raw_low": [7.0, 9.0],
                    "raw_close": [8.0, 10.0],
                    "qfq_open": [8.0, 10.0],
                    "qfq_high": [9.0, 11.0],
                    "qfq_low": [7.0, 9.0],
                    "qfq_close": [8.0, 10.0],
                    "amount": [1000.0, 2000.0],
                    "volume": [100.0, 200.0],
                }
            ).to_parquet(data_dir / "daily_qfq" / f"{code}.parquet", index=False)
        pd.DataFrame(
            {"code": ["000001", "000002"], "name": ["Base", "Other"]}
        ).to_parquet(data_dir / "metadata" / "stock_universe.parquet", index=False)
        pd.DataFrame(
            {
                "code": ["000300"],
                "market": ["sh"],
                "name": ["沪深300"],
                "segment": ["broad"],
                "role": ["大盘权重"],
            }
        ).to_parquet(data_dir / "market" / "index_universe.parquet", index=False)
        pd.DataFrame(
            {
                "index_code": ["000300", "000300"],
                "date": [old_date, recent_date],
                "close": [3000.0, 3300.0],
            }
        ).to_parquet(data_dir / "market" / "index_daily" / "000300.parquet", index=False)
        pd.DataFrame(
            {"code": ["000001", "000002"], "rank": [1, 2]}
        ).to_csv(outputs_dir / "enhanced_vcp" / "2026-07-01_enhanced_vcp_candidates.csv", index=False)

        manifest = build_release(
            Namespace(
                universe="all",
                years=2,
                data_dir=str(data_dir.relative_to(Path.cwd())),
                outputs_dir=str(outputs_dir.relative_to(Path.cwd())),
                out=str(out_dir.relative_to(Path.cwd())),
            )
        )

        self.assertEqual(manifest["stock_count"], 2)
        self.assertEqual(manifest["daily_qfq"]["files"], 2)
        latest = pd.read_parquet(out_dir / "data" / "analysis" / "latest_signals.parquet")
        self.assertEqual(latest["code"].tolist(), ["000001", "000002"])
        daily_two = pd.read_parquet(out_dir / "data" / "daily_qfq" / "000002.parquet")
        self.assertEqual(daily_two["date"].astype(str).tolist(), ["2025-01-02"])
        index_daily = pd.read_parquet(out_dir / "data" / "market" / "index_daily" / "000300.parquet")
        self.assertEqual(index_daily["date"].astype(str).tolist(), ["2025-01-02"])
        candidates = pd.read_csv(out_dir / "outputs" / "enhanced_vcp" / "2026-07-01_enhanced_vcp_candidates.csv")
        self.assertEqual(candidates["code"].astype(str).str.zfill(6).tolist(), ["000001", "000002"])


if __name__ == "__main__":
    unittest.main()
