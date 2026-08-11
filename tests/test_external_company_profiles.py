from __future__ import annotations

import unittest
from datetime import datetime

import pandas as pd

from src.external_company_profiles import (
    _is_fresh,
    build_profile_row,
    parse_eastmoney_profile,
    parse_ths_operate_html,
)


class ExternalCompanyProfilesTest(unittest.TestCase):
    def setUp(self) -> None:
        self.eastmoney_payload = {
            "ssbk": [
                {"BOARD_NAME": "电子", "BOARD_RANK": 1, "IS_PRECISE": None},
                {"BOARD_NAME": "电子化学品Ⅱ", "BOARD_RANK": 2, "IS_PRECISE": "0"},
                {"BOARD_NAME": "电子化学品Ⅲ", "BOARD_RANK": 3, "IS_PRECISE": None},
                {"BOARD_NAME": "湖北板块", "BOARD_RANK": 4, "IS_PRECISE": "0"},
                {"BOARD_NAME": "百日新高", "BOARD_RANK": 5, "IS_PRECISE": None},
                {"BOARD_NAME": "半导体概念", "BOARD_RANK": 6, "IS_PRECISE": "1"},
                {"BOARD_NAME": "中芯概念", "BOARD_RANK": 7, "IS_PRECISE": "1"},
            ],
            "hxtc": [
                {
                    "KEYWORD": "主营业务",
                    "MAINPOINT_CONTENT": (
                        "公司主要从事通用湿电子化学品及功能湿电子化学品的研发、生产及销售，"
                        "产品应用于集成电路湿法工艺。"
                    ),
                },
                {
                    "KEYWORD": "核心竞争力",
                    "MAINPOINT_CONTENT": (
                        "公司掌握超高纯化学品关键技术，并与头部客户建立长期合作关系，"
                        "原材料供应具有产业链保障。"
                    ),
                },
            ],
        }

    def test_parse_eastmoney_industries_and_concepts(self) -> None:
        parsed = parse_eastmoney_profile(self.eastmoney_payload)

        self.assertEqual(
            parsed["eastmoney_industry_hierarchy"],
            ["电子", "电子化学品Ⅱ", "电子化学品Ⅲ"],
        )
        self.assertEqual(parsed["eastmoney_concepts"], ["半导体概念", "中芯概念"])
        self.assertIn("湖北板块", parsed["eastmoney_other_tags"])
        self.assertNotIn("百日新高", parsed["eastmoney_other_tags"])

    def test_parse_ths_operate_html(self) -> None:
        source = """
        <ul class="main_intro_list">
          <li>主营业务：通用湿电子化学品及功能湿电子化学品的研发、生产及销售。</li>
          <li>产品类型：集成电路、湿电子化学品</li>
          <li>产品名称：电子级磷酸、电子级双氧水、电子级硫酸</li>
        </ul>
        """

        parsed = parse_ths_operate_html(source, "688545")

        self.assertEqual(parsed["股票代码"], "688545")
        self.assertEqual(parsed["产品名称"], "电子级磷酸、电子级双氧水、电子级硫酸")

    def test_build_profile_normalizes_semiconductor_materials(self) -> None:
        ths_payload = {
            "主营业务": "通用湿电子化学品及功能湿电子化学品的研发、生产及销售。",
            "产品类型": "集成电路、湿电子化学品",
            "产品名称": "电子级磷酸、电子级双氧水、电子级硫酸",
            "经营范围": "电子专用材料研发、制造及销售。",
        }

        row = build_profile_row(
            "688545",
            "兴福电子",
            self.eastmoney_payload,
            ths_payload,
        )

        self.assertEqual(row["external_industry"], "半导体材料")
        self.assertEqual(row["concepts"], "半导体概念、中芯概念")
        self.assertIn("湿电子化学品", row["market_impression"])
        self.assertIn("技术研发", row["market_impression"])
        self.assertIn("客户认证", row["market_impression"])
        self.assertNotIn("氢氟酸", row["market_impression"])

    def test_cached_profile_freshness_accepts_serialized_timestamp(self) -> None:
        row = pd.Series({"fetched_at": datetime.now().isoformat(timespec="seconds")})

        self.assertTrue(_is_fresh(row, 30, datetime.now()))


if __name__ == "__main__":
    unittest.main()
