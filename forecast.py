"""
BeTrendy Forecasting Module (Phase 2: Backtested & Reliability-Gated).

Uses explainable scikit-learn Ordinary Least Squares Linear Regression:
1. Backtests on the last `backtest_horizon` (8) held-out weekly points.
2. Computes MAE (typical error in 0-100 points) and MAPE (only when actual >= 5).
3. Marks a forecast `is_reliable = False` (and hides predictions in UI) when:
   - Fewer than MIN_POINTS_FOR_BACKTEST (20) historical weekly points exist.
   - Typical backtest error (MAE) exceeds MAX_RELIABLE_MAE (15.0 pts).
   - Search interest is near-zero / completely flat signal.
"""
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional
import numpy as np
from sklearn.linear_model import LinearRegression

MODEL_VERSION = "ols_v1"
BACKTEST_HORIZON = 8
MIN_POINTS_FOR_BACKTEST = 20
DEFAULT_LOOKBACK = 26
MAX_RELIABLE_MAE = 15.0
DISCLAIMER_NOTE = "Estimate based on past search interest, not a guarantee."


def _fit_and_predict(values: np.ndarray, steps: int):
    x_train = np.arange(len(values)).reshape(-1, 1)
    model = LinearRegression()
    model.fit(x_train, values)
    x_future = np.arange(len(values), len(values) + steps).reshape(-1, 1)
    preds = np.clip(model.predict(x_future), 0.0, 100.0)
    slope = float(model.coef_[0])
    intercept = float(model.intercept_)
    r2 = float(model.score(x_train, values)) if np.std(values) > 0 else 0.0
    r2 = max(0.0, min(1.0, r2))
    return preds, slope, intercept, r2


def backtest_series(
    history_values: List[float],
    horizon: int = BACKTEST_HORIZON,
    lookback_window: int = DEFAULT_LOOKBACK,
) -> Dict[str, Any]:
    """
    Hold out the last `horizon` weeks, train on up to `lookback_window` prior weeks,
    and measure typical error (MAE and safe MAPE).
    """
    clean = [float(v) for v in history_values if v is not None]
    if len(clean) < MIN_POINTS_FOR_BACKTEST or len(clean) <= horizon + 4:
        return {
            "can_backtest": False,
            "mae": None,
            "mape": None,
            "backtest_weeks": 0,
            "reason": (
                f"Needs at least {MIN_POINTS_FOR_BACKTEST} weekly data points to backtest "
                f"(currently {len(clean)})."
            ),
        }

    train_full = np.array(clean[:-horizon], dtype=float)
    y_test = np.array(clean[-horizon:], dtype=float)
    train_slice = train_full[-lookback_window:]

    y_pred, _, _, _ = _fit_and_predict(train_slice, horizon)
    abs_err = np.abs(y_test - y_pred)
    mae = float(np.mean(abs_err))

    # Safe MAPE only on non-trivial points (>= 5) to avoid misleading div-by-zero blowups
    valid_mape_mask = y_test >= 5.0
    if valid_mape_mask.any():
        mape = float(np.mean(abs_err[valid_mape_mask] / y_test[valid_mape_mask]) * 100.0)
        mape = round(mape, 1)
    else:
        mape = None

    return {
        "can_backtest": True,
        "mae": round(mae, 2),
        "mape": mape,
        "backtest_weeks": int(horizon),
        "reason": None,
    }


def forecast_item(
    history_values: List[float],
    forecast_steps: int = 8,
    lookback_window: int = DEFAULT_LOOKBACK,
    max_reliable_mae: float = MAX_RELIABLE_MAE,
) -> Dict[str, Any]:
    """Generate a backtested, reliability-gated forecast for one item."""
    clean = [float(v) for v in history_values if v is not None]
    if len(clean) < 4:
        return {
            "model_version": MODEL_VERSION,
            "forecast_values": [],
            "label": None,
            "slope": None,
            "intercept": None,
            "r2_score": None,
            "mae": None,
            "mape": None,
            "backtest_weeks": 0,
            "is_reliable": False,
            "unreliable_reason": f"Not enough real search data yet ({len(clean)} weeks).",
            "lookback_weeks": len(clean),
            "forecast_weeks": 0,
            "disclaimer": DISCLAIMER_NOTE,
        }

    bt = backtest_series(clean, horizon=min(BACKTEST_HORIZON, forecast_steps), lookback_window=lookback_window)

    window = min(len(clean), lookback_window)
    recent_y = np.array(clean[-window:], dtype=float)
    y_pred, slope, intercept, r2 = _fit_and_predict(recent_y, forecast_steps)
    forecast_values = [round(float(v), 1) for v in y_pred]

    is_reliable = True
    unreliable_reason: Optional[str] = None

    if not bt["can_backtest"]:
        is_reliable = False
        unreliable_reason = bt["reason"]
    elif bt["mae"] is not None and bt["mae"] > max_reliable_mae:
        is_reliable = False
        unreliable_reason = (
            f"Forecast hidden: past typical error (±{bt['mae']:.1f} pts) exceeds reliability limit "
            f"(±{max_reliable_mae:.0f} pts)."
        )
    elif float(np.std(recent_y)) < 1.0 and float(np.max(recent_y)) < 5.0:
        is_reliable = False
        unreliable_reason = "Search interest is too low and flat to produce a useful forecast."

    last_actual = clean[-1]
    end_projection = forecast_values[-1]
    pct_change = ((end_projection - last_actual) / max(last_actual, 1.0)) * 100.0

    if slope > 0.25 and pct_change >= 5.0:
        label = "Expected to rise"
    elif slope < -0.25 and pct_change <= -5.0:
        label = "Expected to fall"
    else:
        label = "Expected to hold"

    return {
        "model_version": MODEL_VERSION,
        "forecast_values": forecast_values if is_reliable else [],
        "label": label if is_reliable else None,
        "slope": round(slope, 3),
        "intercept": round(intercept, 2),
        "r2_score": round(r2, 2),
        "mae": bt["mae"],
        "mape": bt["mape"],
        "backtest_weeks": bt["backtest_weeks"],
        "is_reliable": is_reliable,
        "unreliable_reason": unreliable_reason,
        "lookback_weeks": window,
        "forecast_weeks": forecast_steps if is_reliable else 0,
        "disclaimer": DISCLAIMER_NOTE,
    }


def generate_future_dates(last_date_str: str, forecast_steps: int = 8) -> List[str]:
    """Generate future weekly YYYY-MM-DD dates after `last_date_str`."""
    try:
        last_date = datetime.strptime(last_date_str, "%Y-%m-%d")
    except ValueError:
        last_date = datetime.now(timezone.utc)
    return [(last_date + timedelta(weeks=step)).strftime("%Y-%m-%d") for step in range(1, forecast_steps + 1)]
