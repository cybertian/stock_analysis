from __future__ import annotations

import unittest
from pathlib import Path
from uuid import uuid4

from scripts.import_base_stock_from_tdx_block import parse_tdx_block_codes


class ImportBaseStockFromTdxBlockTest(unittest.TestCase):
    def test_parse_tdx_block_codes_accepts_prefixed_codes_and_deduplicates(self) -> None:
        tmp_root = Path(".test_tmp")
        tmp_root.mkdir(exist_ok=True)
        tmpdir = tmp_root / f"tdx_block_{uuid4().hex}"
        tmpdir.mkdir()
        path = tmpdir / "custom.blk"
        try:
            path.write_text(
                "\r\n0000001\r\n1000002\r\n0000001\r\n600036\r\nbad\r\n12345678\r\n",
                encoding="utf-8",
            )

            self.assertEqual(parse_tdx_block_codes(path), ["000001", "000002", "600036"])
        finally:
            if path.exists():
                path.unlink()
            if tmpdir.exists():
                tmpdir.rmdir()


if __name__ == "__main__":
    unittest.main()
