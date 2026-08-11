from __future__ import annotations

import pandas as pd

from src.vcp_structure_quality import evaluate_vcp_structure, score_structure_features


def _complete_features() -> dict:
    return {
        "contraction_count": 3,
        "contraction_ratios": [0.70, 0.60],
        "rising_low_ratio": 1.0,
        "close_range3": 0.02,
        "range3": 0.06,
        "range5": 0.08,
        "range12": 0.12,
        "recent3_volume_ratio20": 0.70,
        "volume_ma5_to_ma20": 0.80,
        "contraction_volume_declining": True,
        "atr5_to_atr20": 0.75,
        "atr10_to_atr50": 0.85,
        "in_range_ratio": 0.95,
        "max_drawdown": 0.30,
        "pivot_spread": 0.04,
    }


def test_structure_score_reaches_100_when_all_components_pass() -> None:
    result = score_structure_features(_complete_features())

    assert result["score_complete"] is True
    assert result["score"] == 100.0


def test_structure_score_does_not_reweight_missing_features() -> None:
    features = _complete_features()
    features["atr10_to_atr50"] = None

    result = score_structure_features(features)

    assert result["score_complete"] is False
    assert result["score"] is None
    assert result["missing_features"] == ["atr10_to_atr50"]


def test_evaluation_date_prevents_future_rows_from_changing_result() -> None:
    dates = pd.bdate_range("2025-01-01", periods=190)
    base = pd.DataFrame(
        {
            "Open": 100.0,
            "High": 102.0,
            "Low": 98.0,
            "Close": 100.0,
            "Volume": 1000.0,
        },
        index=dates,
    )
    cutoff = dates[169]
    first = evaluate_vcp_structure(base.loc[:cutoff], evaluation_date=cutoff)
    changed = base.copy()
    changed.loc[dates[170]:, ["High", "Low", "Close"]] = [180.0, 50.0, 170.0]
    second = evaluate_vcp_structure(changed, evaluation_date=cutoff)

    assert first == second
