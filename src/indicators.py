"""
Macro Indicators Engine.
Calculates 14 multi-dimensional macro ratio indicators, moving averages, trend slopes,
and percentile distributions from market data.
"""

from dataclasses import dataclass
from typing import Dict, Any, Optional
import numpy as np
import pandas as pd

from src.config import DEFAULT_NOMINAL_GDP_TRILLIONS

# Empirical scaling factor converting SPX index level to approximate total US equity
# market capitalization in trillions USD for the SPX/GDP Buffett Indicator.
_SPX_TO_MARKET_CAP_TRILLIONS = 0.0085


@dataclass(frozen=True)
class _IndicatorSpec:
    id: str
    display_name: str
    ratio_tickers: str
    num_key: str
    denom_key: Optional[str]
    meaning_rising: str
    meaning_falling: str
    denom_scale: float = 1.0
    is_spx_gdp: bool = False


# Ordered to preserve dashboard tab, radar chart, and default focus-indicator ordering.
_INDICATOR_SPECS = (
    _IndicatorSpec(
        id="RSP_SPY",
        display_name="Market Breadth (Equal vs Cap Weight)",
        ratio_tickers="RSP / SPY",
        num_key="RSP",
        denom_key="SPY",
        meaning_rising="Broad market participation expanding beyond Mega-Caps",
        meaning_falling="Mega-cap concentration; narrow leadership / breadth divergence",
    ),
    _IndicatorSpec(
        id="GLD_SPX",
        display_name="Macro Risk Sentiment / Inflation Hedge",
        ratio_tickers="GLD / SPX",
        num_key="GLD",
        denom_key="_SPX",
        meaning_rising="Risk-off flight to safety / stagflation and hedge demand",
        meaning_falling="Risk-on equity dominance; capital favoring productive assets",
    ),
    _IndicatorSpec(
        id="NDX_SPX",
        display_name="Tech Momentum vs Broad Market",
        ratio_tickers="NDX / SPX",
        num_key="_NDX",
        denom_key="_SPX",
        meaning_rising="Tech leadership and growth multiple expansion",
        meaning_falling="Tech lagging; defensive/value rotation underway",
    ),
    _IndicatorSpec(
        id="IWM_SPY",
        display_name="Small Cap Strength / Economic Sentiment",
        ratio_tickers="IWM / SPY",
        num_key="IWM",
        denom_key="SPY",
        meaning_rising="Small-cap acceleration; domestic liquidity and growth expansion",
        meaning_falling="Small-cap lag; tight credit conditions and large-cap refuge",
    ),
    _IndicatorSpec(
        id="SPX_GDP",
        display_name="Macro Valuation (S&P to US GDP Ratio)",
        ratio_tickers="SPX / GDP",
        num_key="_SPX",
        denom_key=None,
        meaning_rising="Equity market valuation expanding relative to GDP",
        meaning_falling="Valuation contracting toward historic fair-value mean",
        is_spx_gdp=True,
    ),
    _IndicatorSpec(
        id="SPHB_SPLV",
        display_name="Speculative Appetite vs Capital Preservation",
        ratio_tickers="SPHB / SPLV",
        num_key="SPHB",
        denom_key="SPLV",
        meaning_rising="Aggressive risk-on appetite; high beta outperformance",
        meaning_falling="Defensive capital preservation; flight to low-volatility",
    ),
    _IndicatorSpec(
        id="XLY_XLP",
        display_name="Cyclical Growth vs Defensive Consumer",
        ratio_tickers="XLY / XLP",
        num_key="XLY",
        denom_key="XLP",
        meaning_rising="Consumer confidence robust; cyclical discretionary spending",
        meaning_falling="Consumer caution; defensive staple rotation and slowdown watch",
    ),
    _IndicatorSpec(
        id="VIX_SPX",
        display_name="Normalized Market Fear vs Index Trend",
        ratio_tickers="VIX / SPX",
        num_key="VIX",
        denom_key="_SPX",
        meaning_rising="Elevated volatility and fear premium escalating",
        meaning_falling="Volatility compressing; steady market trend and low hedging demand",
        denom_scale=0.01,
    ),
    _IndicatorSpec(
        id="COPX_GLD",
        display_name="Global Industrial Pulse vs Monetary Fear",
        ratio_tickers="COPX / GLD",
        num_key="COPX",
        denom_key="GLD",
        meaning_rising="Physical infrastructure and industrial demand expanding faster than fear",
        meaning_falling="Industrial manufacturing slowdown; flight to monetary safety and gold",
    ),
    _IndicatorSpec(
        id="HYG_LQD",
        display_name="Corporate Credit Solvency & Risk Spread",
        ratio_tickers="HYG / LQD",
        num_key="HYG",
        denom_key="LQD",
        meaning_rising="Corporate credit spreads tightening; borrowing health and liquidity strong",
        meaning_falling="Credit default spreads widening; corporate debt distress and tightening",
    ),
    _IndicatorSpec(
        id="TIP_IEF",
        display_name="Real Interest Rates & Cost of Capital",
        ratio_tickers="TIP / IEF",
        num_key="TIP",
        denom_key="IEF",
        meaning_rising="Breakeven inflation rising / real yields supportive of pricing power and growth",
        meaning_falling="Real yields tightening / higher real cost of capital compressing long-duration multiples",
    ),
    _IndicatorSpec(
        id="VIX9D_VIX",
        display_name="Volatility Term Structure Shock Inversion",
        ratio_tickers="VIX9D / VIX",
        num_key="VIX9D",
        denom_key="VIX",
        meaning_rising="Acute short-term panic shock; term structure inverting into backwardation",
        meaning_falling="Healthy volatility contango; market pricing calm and low crash anxiety",
    ),
    _IndicatorSpec(
        id="XBI_XLV",
        display_name="Human Health Innovation vs Defensive Pharma",
        ratio_tickers="XBI / XLV",
        num_key="XBI",
        denom_key="XLV",
        meaning_rising="Speculative venture appetite expanding in human health breakthroughs",
        meaning_falling="Capital retreating into mature defensive dividend pharma",
    ),
    _IndicatorSpec(
        id="PKG_SPY",
        display_name="Physical Goods Shipping & Packaging Velocity",
        ratio_tickers="PKG / SPY",
        num_key="PKG",
        denom_key="SPY",
        meaning_rising="Real-world goods packaging and shipment volumes expanding",
        meaning_falling="Physical product delivery slowdown; digital-only divergence",
    ),
)


def _dedupe_series(series: pd.Series) -> pd.Series:
    if isinstance(series.index, pd.DatetimeIndex) and series.index.tz is not None:
        idx = pd.to_datetime(series.index, utc=True).normalize().tz_localize(None)
        series = pd.Series(series.to_numpy(), index=idx)
    if series.index.is_unique:
        return series
    return series[~series.index.duplicated(keep="last")]


def _validate_nominal_gdp(nominal_gdp_trillions: Any) -> None:
    if (
        isinstance(nominal_gdp_trillions, bool)
        or not isinstance(nominal_gdp_trillions, (int, float, np.number))
        or not np.isfinite(nominal_gdp_trillions)
        or nominal_gdp_trillions <= 0
    ):
        raise ValueError(
            f"nominal_gdp_trillions must be a finite positive number, got {nominal_gdp_trillions!r}"
        )


def _round_ratio(value: float) -> float:
    return round(value, 4 if abs(value) < 10 else 2)


class MacroIndicatorCalculator:
    """
    Computes macro relative strength indicators and trend dynamics.
    """

    @staticmethod
    def calculate_linear_slope(series: pd.Series, lookback: int = 15) -> float:
        """
        Calculates normalized percentage slope over lookback period.
        """
        clean_s = series.replace([np.inf, -np.inf], np.nan).dropna()
        if len(clean_s) < 3 or lookback < 2:
            return 0.0

        window = min(lookback, len(clean_s))
        y = clean_s.iloc[-window:].values
        x = np.arange(len(y))

        cov_mat = np.cov(x, y, ddof=1)
        var = cov_mat[0, 0]
        slope = cov_mat[0, 1] / var if var != 0 else 0.0

        mean_val = np.mean(y)
        if mean_val == 0:
            return 0.0
        return float((slope / mean_val) * 100.0)

    @staticmethod
    def calculate_percentile(series: pd.Series, current_val: float) -> float:
        """
        Computes the percentile rank of the current value in the series (0 to 100).
        """
        clean_s = series.dropna()
        if len(clean_s) == 0:
            return 50.0
        return float((clean_s < current_val).mean() * 100.0)

    @staticmethod
    def determine_trend_direction(slope: float, current_vs_ma: float) -> str:
        """
        Determines clean trend direction.
        """
        if slope > 0.15 and current_vs_ma > 0.5:
            return "Strong Rising"
        if slope > 0.03:
            return "Rising"
        if slope < -0.15 and current_vs_ma < -0.5:
            return "Strong Falling"
        if slope < -0.03:
            return "Falling"
        return "Flat / Neutral"

    @classmethod
    def compute_indicator_profile(
        cls,
        name: str,
        display_name: str,
        ratio_tickers: str,
        num_series: pd.Series,
        denom_series: Optional[pd.Series] = None,
        meaning_rising: str = "",
        meaning_falling: str = "",
        nominal_gdp_trillions: float = DEFAULT_NOMINAL_GDP_TRILLIONS,
        is_spx_gdp: bool = False,
    ) -> Dict[str, Any]:
        """
        Computes metrics for a single ratio indicator.
        """
        if is_spx_gdp:
            _validate_nominal_gdp(nominal_gdp_trillions)
            num_clean = _dedupe_series(num_series).dropna()
            ratio_series = (num_clean * _SPX_TO_MARKET_CAP_TRILLIONS / nominal_gdp_trillions) * 100.0
        else:
            if denom_series is None:
                raise ValueError("denom_series is required when is_spx_gdp is False")
            df = pd.DataFrame(
                {"num": _dedupe_series(num_series), "denom": _dedupe_series(denom_series)}
            ).dropna()
            df = df[df["denom"] != 0]
            ratio_series = df["num"] / df["denom"]

        ratio_series = ratio_series.replace([np.inf, -np.inf], np.nan).dropna()
        if len(ratio_series) < 5:
            return {
                "id": name,
                "display_name": display_name,
                "ratio_tickers": ratio_tickers,
                "current_value": 0.0,
                "ma50": 0.0,
                "diff_ma50_pct": 0.0,
                "ma50_status": "N/A",
                "slope_pct": 0.0,
                "trend_signal": "Insufficient Data",
                "percentile_90d": 50.0,
                "raw_sentiment_score": 0.0,
                "market_meaning": "Insufficient historical data",
                "history": [],
                "history_dates": [],
                "history_ma50": [],
            }

        current_val = float(ratio_series.iloc[-1])
        ma50_series = ratio_series.rolling(window=min(50, len(ratio_series)), min_periods=5).mean()
        current_ma50 = float(ma50_series.iloc[-1])

        diff_ma50_pct = ((current_val - current_ma50) / current_ma50 * 100.0) if current_ma50 != 0 else 0.0
        slope = cls.calculate_linear_slope(ratio_series, lookback=15)
        percentile = cls.calculate_percentile(ratio_series, current_val)
        trend_direction = cls.determine_trend_direction(slope, diff_ma50_pct)

        if diff_ma50_pct > 1.0:
            ma50_status = f"Above (+{diff_ma50_pct:.2f}%)"
        elif diff_ma50_pct < -1.0:
            ma50_status = f"Below ({diff_ma50_pct:.2f}%)"
        else:
            ma50_status = f"At MA ({diff_ma50_pct:+.2f}%)"

        if "Rising" in trend_direction:
            meaning = meaning_rising
            raw_score = 1.5 if "Strong" in trend_direction else 1.0
        elif "Falling" in trend_direction:
            meaning = meaning_falling
            raw_score = -1.5 if "Strong" in trend_direction else -1.0
        else:
            meaning = "Consolidating / Neutral Transition"
            raw_score = 0.0

        if diff_ma50_pct > 0:
            raw_score += 0.5
        elif diff_ma50_pct < 0:
            raw_score -= 0.5

        tail_len = min(60, len(ratio_series))
        tail_ratio = ratio_series.iloc[-tail_len:]
        tail_ma50 = ma50_series.iloc[-tail_len:]

        dates_list = [
            idx.strftime("%Y-%m-%d")
            if hasattr(idx, "strftime")
            else (idx[:10] if isinstance(idx, str) and len(idx) >= 10 else str(idx))
            for idx in tail_ratio.index
        ]
        history_vals = [_round_ratio(float(v)) for v in tail_ratio]
        history_ma50_vals = [
            _round_ratio(float(m)) if not pd.isna(m) else h_val
            for m, h_val in zip(tail_ma50, history_vals)
        ]

        return {
            "id": name,
            "display_name": display_name,
            "ratio_tickers": ratio_tickers,
            "current_value": _round_ratio(current_val),
            "ma50": _round_ratio(current_ma50),
            "diff_ma50_pct": round(diff_ma50_pct, 2),
            "ma50_status": ma50_status,
            "slope_pct": round(slope, 3),
            "trend_signal": trend_direction,
            "percentile_90d": round(percentile, 1),
            "raw_sentiment_score": round(raw_score, 2),
            "market_meaning": meaning,
            "history": history_vals,
            "history_dates": dates_list,
            "history_ma50": history_ma50_vals,
        }

    @classmethod
    def compute_all_indicators(
        cls,
        price_data: Dict[str, pd.Series],
        nominal_gdp: float = DEFAULT_NOMINAL_GDP_TRILLIONS,
    ) -> Dict[str, Dict[str, Any]]:
        """
        Computes all 14 multi-dimensional macro indicators.
        """
        _validate_nominal_gdp(nominal_gdp)
        series_map: Dict[str, pd.Series] = dict(price_data)
        spx_series = price_data.get("SPX")
        spy_series = price_data.get("SPY")
        if spx_series is not None and len(spx_series) > 0:
            series_map["_SPX"] = spx_series
        elif spy_series is not None and len(spy_series) > 0:
            series_map["_SPX"] = spy_series * 10.0

        qqq_series = price_data.get("QQQ")
        ndx_series = qqq_series if (qqq_series is not None and len(qqq_series) > 0) else price_data.get("NDX")
        if ndx_series is not None and len(ndx_series) > 0:
            series_map["_NDX"] = ndx_series

        indicators: Dict[str, Dict[str, Any]] = {}
        for spec in _INDICATOR_SPECS:
            num_series = series_map.get(spec.num_key)
            if num_series is None or len(num_series) == 0:
                continue

            if spec.is_spx_gdp:
                indicators[spec.id] = cls.compute_indicator_profile(
                    name=spec.id,
                    display_name=spec.display_name,
                    ratio_tickers=spec.ratio_tickers,
                    num_series=num_series,
                    denom_series=None,
                    meaning_rising=spec.meaning_rising,
                    meaning_falling=spec.meaning_falling,
                    nominal_gdp_trillions=nominal_gdp,
                    is_spx_gdp=True,
                )
                continue

            denom_series = series_map.get(spec.denom_key) if spec.denom_key else None
            if denom_series is None or len(denom_series) == 0:
                continue
            if spec.denom_scale != 1.0:
                denom_series = denom_series * spec.denom_scale

            indicators[spec.id] = cls.compute_indicator_profile(
                name=spec.id,
                display_name=spec.display_name,
                ratio_tickers=spec.ratio_tickers,
                num_series=num_series,
                denom_series=denom_series,
                meaning_rising=spec.meaning_rising,
                meaning_falling=spec.meaning_falling,
            )

        return indicators
