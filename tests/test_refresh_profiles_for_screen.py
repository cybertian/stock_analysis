from __future__ import annotations

import time
import unittest
from pathlib import Path

from scripts.refresh_profiles_for_screen import load_screen_targets, resolve_screen_paths


class RefreshProfilesForScreenTest(unittest.TestCase):
    @staticmethod
    def workspace_test_dir(name: str) -> Path:
        root = Path.cwd() / ".test_tmp" / "refresh_profiles_for_screen"
        path = root / f"{name}_{time.time_ns()}"
        path.mkdir(parents=True)
        return path

    def test_resolve_screen_paths_uses_newest_match(self) -> None:
        root = self.workspace_test_dir("latest")
        older = root / "2026-07-02_activation_candidates.csv"
        newer = root / "2026-07-03_activation_candidates.csv"
        older.write_text("code,name\n000001,old\n", encoding="utf-8")
        time.sleep(0.01)
        newer.write_text("code,name\n000002,new\n", encoding="utf-8")

        paths = resolve_screen_paths([], [str(root / "*_activation_candidates.csv")])

        self.assertEqual(paths, [newer])

    def test_load_screen_targets_deduplicates_multiple_screens(self) -> None:
        root = self.workspace_test_dir("targets")
        activation = root / "activation.csv"
        pullback = root / "pullback.csv"
        activation.write_text(
            "code,name\n1,Alpha\n000002,Beta\n",
            encoding="utf-8",
        )
        pullback.write_text(
            "code,name\n000001,Alpha later\n000003,Gamma\nbad,Bad\n",
            encoding="utf-8",
        )

        targets = load_screen_targets([activation, pullback])

        self.assertEqual(targets["code"].tolist(), ["000001", "000002", "000003"])
        self.assertEqual(targets["name"].tolist(), ["Alpha", "Beta", "Gamma"])


if __name__ == "__main__":
    unittest.main()
