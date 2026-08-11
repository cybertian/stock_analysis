from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import pandas as pd


@dataclass(frozen=True)
class VcpStructureParams:
    lookback_days: int = 160
    atr_period: int = 14
    atr_multiplier: float = 1.5
    min_contraction_days: int = 2
    max_contractions: int = 4


def _ratio(high: float, low: float) -> float | None:
    return high / low - 1.0 if low > 0 else None


def _true_range(frame: pd.DataFrame) -> pd.Series:
    previous_close = frame["Close"].shift(1)
    return pd.concat(
        [
            frame["High"] - frame["Low"],
            (frame["High"] - previous_close).abs(),
            (frame["Low"] - previous_close).abs(),
        ],
        axis=1,
    ).max(axis=1)


def detect_atr_swings(
    frame: pd.DataFrame, params: VcpStructureParams
) -> tuple[list[tuple[int, float]], list[tuple[int, float]]]:
    """Return confirmed ATR ZigZag highs and lows for chronological data."""
    if len(frame) < params.atr_period + 2:
        return [], []

    highs = frame["High"].astype(float).to_list()
    lows = frame["Low"].astype(float).to_list()
    atr = _true_range(frame).rolling(params.atr_period).mean().to_list()

    initial_end = min(params.atr_period, len(frame))
    extreme_idx = max(range(initial_end), key=lambda idx: highs[idx])
    extreme_value = highs[extreme_idx]
    direction = 1  # 1 confirms a high next; -1 confirms a low next.
    swing_highs: list[tuple[int, float]] = []
    swing_lows: list[tuple[int, float]] = []

    for idx in range(extreme_idx + 1, len(frame)):
        threshold = atr[idx]
        if pd.isna(threshold) or threshold <= 0:
            continue
        reversal = float(threshold) * params.atr_multiplier
        if direction == 1:
            if highs[idx] > extreme_value:
                extreme_idx, extreme_value = idx, highs[idx]
            elif extreme_value - lows[idx] >= reversal:
                swing_highs.append((extreme_idx, float(extreme_value)))
                direction = -1
                extreme_idx, extreme_value = idx, lows[idx]
        else:
            if lows[idx] < extreme_value:
                extreme_idx, extreme_value = idx, lows[idx]
            elif highs[idx] - extreme_value >= reversal:
                swing_lows.append((extreme_idx, float(extreme_value)))
                direction = 1
                extreme_idx, extreme_value = idx, highs[idx]

    return swing_highs, swing_lows


def _build_contractions(
    start_high: tuple[int, float],
    swing_highs: list[tuple[int, float]],
    swing_lows: list[tuple[int, float]],
    frame: pd.DataFrame,
    params: VcpStructureParams,
) -> list[dict[str, Any]]:
    contractions: list[dict[str, Any]] = []
    current_high_idx, current_high = start_high

    for _ in range(params.max_contractions):
        low = next(
            (
                point
                for point in swing_lows
                if point[0] > current_high_idx
                and point[0] - current_high_idx >= params.min_contraction_days
            ),
            None,
        )
        if low is None:
            break
        low_idx, low_value = low
        depth = (current_high - low_value) / current_high if current_high > 0 else None
        if depth is None or depth <= 0:
            break
        contractions.append(
            {
                "label": f"T{len(contractions) + 1}",
                "high_idx": current_high_idx,
                "high_date": pd.Timestamp(frame.index[current_high_idx]).date().isoformat(),
                "high_price": round(current_high, 2),
                "low_idx": low_idx,
                "low_date": pd.Timestamp(frame.index[low_idx]).date().isoformat(),
                "low_price": round(low_value, 2),
                "depth": depth,
                "duration_days": low_idx - current_high_idx,
            }
        )
        next_high = next((point for point in swing_highs if point[0] > low_idx), None)
        if next_high is None:
            break
        current_high_idx, current_high = next_high

    return contractions


def _contraction_volume_declining(
    frame: pd.DataFrame, contractions: list[dict[str, Any]]
) -> tuple[bool, list[float]]:
    averages: list[float] = []
    for contraction in contractions:
        segment = frame.iloc[
            contraction["high_idx"] : contraction["low_idx"] + 1
        ]["Volume"]
        if segment.empty or segment.isna().all():
            continue
        averages.append(float(segment.mean()))
    declining = len(averages) >= 2 and all(
        averages[idx] > averages[idx + 1] for idx in range(len(averages) - 1)
    )
    return declining, averages


def score_structure_features(features: dict[str, Any]) -> dict[str, Any]:
    required = [
        "contraction_count",
        "contraction_ratios",
        "rising_low_ratio",
        "close_range3",
        "range3",
        "range5",
        "range12",
        "recent3_volume_ratio20",
        "volume_ma5_to_ma20",
        "contraction_volume_declining",
        "atr5_to_atr20",
        "atr10_to_atr50",
        "in_range_ratio",
        "max_drawdown",
        "pivot_spread",
    ]
    missing = [key for key in required if features.get(key) is None]
    if missing:
        return {
            "score_complete": False,
            "score": None,
            "components": {},
            "missing_features": missing,
        }

    count = int(features["contraction_count"])
    ratios = list(features["contraction_ratios"])
    contraction_score = 0.0
    if count >= 2:
        contraction_score += 8.0
    if count >= 3:
        contraction_score += 5.0
    if ratios:
        contraction_score += 8.0 * sum(ratio < 1.0 for ratio in ratios) / len(ratios)
        if all(ratio <= 0.75 for ratio in ratios):
            contraction_score += 4.0
    contraction_score = min(25.0, contraction_score)

    components = {
        "contraction_progression": contraction_score,
        "rising_lows": 15.0 * float(features["rising_low_ratio"]),
        "terminal_price_tightness": (
            (8.0 if features["close_range3"] <= 0.03 else 0.0)
            + (6.0 if features["range3"] <= 0.07 else 0.0)
            + (6.0 if features["range5"] < features["range12"] else 0.0)
        ),
        "volume_contraction": (
            (6.0 if features["recent3_volume_ratio20"] <= 0.80 else 0.0)
            + (5.0 if features["volume_ma5_to_ma20"] <= 0.85 else 0.0)
            + (4.0 if features["contraction_volume_declining"] else 0.0)
        ),
        "atr_compression": (
            (6.0 if features["atr5_to_atr20"] <= 0.80 else 0.0)
            + (4.0 if features["atr10_to_atr50"] <= 0.90 else 0.0)
        ),
        "base_integrity": (
            (6.0 if features["in_range_ratio"] >= 0.90 else 0.0)
            + (4.0 if features["max_drawdown"] <= 0.50 else 0.0)
        ),
        "pivot_clarity": 5.0 if features["pivot_spread"] <= 0.05 else 0.0,
    }
    score = round(sum(components.values()), 2)
    return {
        "score_complete": True,
        "score": score,
        "components": {key: round(value, 2) for key, value in components.items()},
        "missing_features": [],
    }


def evaluate_vcp_structure(
    history: pd.DataFrame,
    params: VcpStructureParams | None = None,
    evaluation_date: pd.Timestamp | str | None = None,
) -> dict[str, Any]:
    params = params or VcpStructureParams()
    frame = history.copy()
    if evaluation_date is not None:
        frame = frame.loc[: pd.Timestamp(evaluation_date)]
    frame = frame.dropna(subset=["High", "Low", "Close", "Volume"]).sort_index()
    if len(frame) < params.lookback_days:
        return {
            "vcp_structure_score_complete": False,
            "vcp_structure_score": None,
            "vcp_structure_type": "INSUFFICIENT_DATA",
            "vcp_structure_failures": "insufficient_lookback",
        }

    frame = frame.tail(params.lookback_days).copy()
    swing_highs, swing_lows = detect_atr_swings(frame, params)
    if not swing_highs or not swing_lows:
        return {
            "vcp_structure_score_complete": False,
            "vcp_structure_score": None,
            "vcp_structure_type": "NO_STRUCTURE",
            "vcp_structure_failures": "insufficient_confirmed_swings",
        }

    candidates = []
    for start_high in sorted(swing_highs, key=lambda point: point[1], reverse=True)[:3]:
        contractions = _build_contractions(
            start_high, swing_highs, swing_lows, frame, params
        )
        if contractions:
            candidates.append(contractions)
    if not candidates:
        return {
            "vcp_structure_score_complete": False,
            "vcp_structure_score": None,
            "vcp_structure_type": "NO_STRUCTURE",
            "vcp_structure_failures": "no_contractions",
        }

    best: dict[str, Any] | None = None
    true_range = _true_range(frame)
    for contractions in candidates:
        depths = [float(item["depth"]) for item in contractions]
        contraction_ratios = [
            depths[idx] / depths[idx - 1]
            for idx in range(1, len(depths))
            if depths[idx - 1] > 0
        ]
        lows = [float(item["low_price"]) for item in contractions]
        rising_low_ratio = (
            sum(lows[idx] > lows[idx - 1] for idx in range(1, len(lows)))
            / (len(lows) - 1)
            if len(lows) >= 2
            else 0.0
        )
        highs = [float(item["high_price"]) for item in contractions]
        pivot_spread = _ratio(max(highs), min(highs)) if highs else None

        start_idx = int(contractions[0]["high_idx"])
        base = frame.iloc[start_idx:]
        base_high = float(contractions[0]["high_price"])
        base_low = float(base["Low"].min())
        in_range_ratio = float(base["Close"].between(base_low, base_high).mean())
        max_drawdown = (base_high - base_low) / base_high if base_high > 0 else None

        pre_current = frame.iloc[:-1]
        volume_ma20 = float(pre_current["Volume"].tail(20).mean())
        recent3_volume_ratio20 = (
            float(pre_current["Volume"].tail(3).mean()) / volume_ma20
            if volume_ma20 > 0
            else None
        )
        volume_ma5_to_ma20 = (
            float(pre_current["Volume"].tail(5).mean()) / volume_ma20
            if volume_ma20 > 0
            else None
        )
        volume_declining, contraction_volumes = _contraction_volume_declining(
            frame, contractions
        )

        recent3 = frame.tail(3)
        recent5 = frame.tail(5)
        recent12 = frame.tail(12)
        close_range3 = _ratio(
            float(recent3["Close"].max()), float(recent3["Close"].min())
        )
        range3 = _ratio(float(recent3["High"].max()), float(recent3["Low"].min()))
        range5 = _ratio(float(recent5["High"].max()), float(recent5["Low"].min()))
        range12 = _ratio(
            float(recent12["High"].max()), float(recent12["Low"].min())
        )
        atr20 = float(true_range.tail(20).mean())
        atr50 = float(true_range.tail(50).mean())
        atr5_to_atr20 = float(true_range.tail(5).mean()) / atr20 if atr20 > 0 else None
        atr10_to_atr50 = (
            float(true_range.tail(10).mean()) / atr50 if atr50 > 0 else None
        )

        features = {
            "contraction_count": len(contractions),
            "contraction_ratios": contraction_ratios,
            "rising_low_ratio": rising_low_ratio,
            "close_range3": close_range3,
            "range3": range3,
            "range5": range5,
            "range12": range12,
            "recent3_volume_ratio20": recent3_volume_ratio20,
            "volume_ma5_to_ma20": volume_ma5_to_ma20,
            "contraction_volume_declining": volume_declining,
            "atr5_to_atr20": atr5_to_atr20,
            "atr10_to_atr50": atr10_to_atr50,
            "in_range_ratio": in_range_ratio,
            "max_drawdown": max_drawdown,
            "pivot_spread": pivot_spread,
        }
        scored = score_structure_features(features)
        candidate = {
            "contractions": contractions,
            "features": features,
            "contraction_volumes": contraction_volumes,
            **scored,
        }
        if best is None or (candidate["score"] or -1) > (best["score"] or -1):
            best = candidate

    assert best is not None
    contractions = best["contractions"]
    count = len(contractions)
    structure_type = (
        "THREE_LEG_VCP" if count >= 3 else "TWO_LEG_VCP" if count == 2 else "SHORT_VCP"
    )
    features = best["features"]
    return {
        "vcp_structure_score_complete": bool(best["score_complete"]),
        "vcp_structure_score": best["score"],
        "vcp_structure_type": structure_type,
        "vcp_structure_components": best["components"],
        "vcp_structure_failures": "",
        "vcp_contraction_count": count,
        "vcp_contractions": contractions,
        "vcp_contraction_depths_pct": [round(item["depth"] * 100.0, 2) for item in contractions],
        "vcp_contraction_ratios": [round(value, 3) for value in features["contraction_ratios"]],
        "vcp_main_pivot": round(float(contractions[-1]["high_price"]), 2),
        "vcp_pivot_spread_pct": round(float(features["pivot_spread"]) * 100.0, 2),
        "vcp_rising_low_ratio_pct": round(float(features["rising_low_ratio"]) * 100.0, 2),
        "vcp_recent3_volume_ratio20": round(float(features["recent3_volume_ratio20"]), 3),
        "vcp_volume_ma5_to_ma20": round(float(features["volume_ma5_to_ma20"]), 3),
        "vcp_contraction_volume_declining": bool(features["contraction_volume_declining"]),
        "vcp_atr5_to_atr20": round(float(features["atr5_to_atr20"]), 3),
        "vcp_atr10_to_atr50": round(float(features["atr10_to_atr50"]), 3),
        "vcp_in_range_ratio_pct": round(float(features["in_range_ratio"]) * 100.0, 2),
        "vcp_structure_drawdown_pct": round(float(features["max_drawdown"]) * 100.0, 2),
    }
