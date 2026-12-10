import pytest
import numpy as np
import pandas as pd
from src.indicators import MacroIndicatorCalculator

def test_slope_calculation():
    # Exact ddof parity check: linear series [100, 101, 102, 103, 104] has slope 1.0, mean 102.0
    linear = pd.Series([100.0, 101.0, 102.0, 103.0, 104.0])
    slope_linear = MacroIndicatorCalculator.calculate_linear_slope(linear, lookback=5)
    assert slope_linear == pytest.approx((1.0 / 102.0) * 100.0, rel=1e-6)

    # Uptrending series
    series_up = pd.Series([10.0, 11.0, 12.0, 13.0, 14.0, 15.0])
    slope_up = MacroIndicatorCalculator.calculate_linear_slope(series_up, lookback=5)
    assert slope_up > 0.0

    # Downtrending series
    series_down = pd.Series([15.0, 14.0, 13.0, 12.0, 11.0, 10.0])
    slope_down = MacroIndicatorCalculator.calculate_linear_slope(series_down, lookback=5)
    assert slope_down < 0.0

def test_percentile_calculation():
    series = pd.Series([10.0, 20.0, 30.0, 40.0, 50.0])
    p_min = MacroIndicatorCalculator.calculate_percentile(series, 10.0)
    assert p_min == 0.0

    p_max = MacroIndicatorCalculator.calculate_percentile(series, 55.0)
    assert p_max == 100.0

    p_mid = MacroIndicatorCalculator.calculate_percentile(series, 35.0)
    assert 50.0 <= p_mid <= 70.0

def test_compute_all_indicators():
    dates = pd.date_range("2026-01-01", periods=60, freq="B")
    mock_data = {
        "SPY": pd.Series(500.0 + np.linspace(0, 10, 60), index=dates),
        "SPX": pd.Series(5000.0 + np.linspace(0, 100, 60), index=dates),
        "RSP": pd.Series(160.0 + np.linspace(0, 2, 60), index=dates),
        "GLD": pd.Series(210.0 + np.linspace(0, -3, 60), index=dates),
        "QQQ": pd.Series(440.0 + np.linspace(0, 15, 60), index=dates),
        "IWM": pd.Series(200.0 + np.linspace(0, 4, 60), index=dates),
        "SPHB": pd.Series(85.0 + np.linspace(0, 5, 60), index=dates),
        "SPLV": pd.Series(68.0 + np.linspace(0, 1, 60), index=dates),
        "XLY": pd.Series(180.0 + np.linspace(0, 8, 60), index=dates),
        "XLP": pd.Series(78.0 + np.linspace(0, 1, 60), index=dates),
        "VIX": pd.Series(15.0 + np.linspace(0, -2, 60), index=dates),
    }

    indicators = MacroIndicatorCalculator.compute_all_indicators(mock_data)
    assert len(indicators) == 8
    assert "RSP_SPY" in indicators
    assert "GLD_SPX" in indicators
    assert "NDX_SPX" in indicators
    assert "IWM_SPY" in indicators
    assert "SPX_GDP" in indicators
    assert "SPHB_SPLV" in indicators
    assert "XLY_XLP" in indicators
    assert "VIX_SPX" in indicators

    for k, ind in indicators.items():
        assert "current_value" in ind
        assert "ma50" in ind
        assert "trend_signal" in ind
        assert "market_meaning" in ind

def test_compute_all_14_indicators():
    dates = pd.date_range("2026-01-01", periods=60, freq="B")
    mock_data_14 = {
        "SPY": pd.Series(500.0 + np.linspace(0, 10, 60), index=dates),
        "SPX": pd.Series(5000.0 + np.linspace(0, 100, 60), index=dates),
        "RSP": pd.Series(160.0 + np.linspace(0, 2, 60), index=dates),
        "GLD": pd.Series(210.0 + np.linspace(0, -3, 60), index=dates),
        "QQQ": pd.Series(440.0 + np.linspace(0, 15, 60), index=dates),
        "IWM": pd.Series(200.0 + np.linspace(0, 4, 60), index=dates),
        "SPHB": pd.Series(85.0 + np.linspace(0, 5, 60), index=dates),
        "SPLV": pd.Series(68.0 + np.linspace(0, 1, 60), index=dates),
        "XLY": pd.Series(180.0 + np.linspace(0, 8, 60), index=dates),
        "XLP": pd.Series(78.0 + np.linspace(0, 1, 60), index=dates),
        "VIX": pd.Series(15.0 + np.linspace(0, -2, 60), index=dates),
        "COPX": pd.Series(74.0 + np.linspace(0, 4, 60), index=dates),
        "HYG": pd.Series(77.0 + np.linspace(0, 1, 60), index=dates),
        "LQD": pd.Series(104.0 + np.linspace(0, -1, 60), index=dates),
        "TIP": pd.Series(106.0 + np.linspace(0, 0.5, 60), index=dates),
        "IEF": pd.Series(91.0 + np.linspace(0, -0.5, 60), index=dates),
        "XBI": pd.Series(150.0 + np.linspace(0, 6, 60), index=dates),
        "XLV": pd.Series(179.0 + np.linspace(0, 2, 60), index=dates),
        "PKG": pd.Series(253.0 + np.linspace(0, 8, 60), index=dates),
        "VIX9D": pd.Series(17.5 + np.linspace(0, -1, 60), index=dates),
    }

    indicators = MacroIndicatorCalculator.compute_all_indicators(mock_data_14)
    assert len(indicators) == 14
    for key in [
        "RSP_SPY", "GLD_SPX", "NDX_SPX", "IWM_SPY", "SPX_GDP",
        "SPHB_SPLV", "XLY_XLP", "VIX_SPX", "COPX_GLD", "HYG_LQD",
        "TIP_IEF", "VIX9D_VIX", "XBI_XLV", "PKG_SPY"
    ]:
        assert key in indicators
        assert "current_value" in indicators[key]
        assert "trend_signal" in indicators[key]
        assert "market_meaning" in indicators[key]


def test_duplicate_dates_and_zero_denominator_handled():
    dates_num = pd.to_datetime(["2026-01-01", "2026-01-02", "2026-01-03", "2026-01-04", "2026-01-05", "2026-01-05"])
    num = pd.Series([10.0, 11.0, 12.0, 13.0, 14.0, 15.0], index=dates_num)

    dates_denom = pd.to_datetime(["2026-01-01", "2026-01-02", "2026-01-03", "2026-01-04", "2026-01-05", "2026-01-06"])
    denom = pd.Series([5.0, 0.0, 5.0, 5.0, 5.0, 5.0], index=dates_denom)

    # Should not crash on duplicate labels, keeps latest value (15.0 / 5.0 = 3.0), drops zero denom
    profile = MacroIndicatorCalculator.compute_indicator_profile(
        name="TEST",
        display_name="Test Ratio",
        ratio_tickers="NUM / DENOM",
        num_series=num,
        denom_series=denom,
        meaning_rising="Up",
        meaning_falling="Down",
    )
    assert profile["trend_signal"] == "Insufficient Data"  # only 4 non-zero overlapping dates

    # With 6 valid overlapping dates + duplicate on last day
    dates_num2 = pd.to_datetime(["2026-01-01", "2026-01-02", "2026-01-03", "2026-01-04", "2026-01-05", "2026-01-06", "2026-01-06"])
    num2 = pd.Series([10.0, 11.0, 12.0, 13.0, 14.0, 15.0, 20.0], index=dates_num2)
    denom2 = pd.Series([5.0, 5.0, 5.0, 5.0, 5.0, 5.0], index=dates_denom)
    profile2 = MacroIndicatorCalculator.compute_indicator_profile(
        name="TEST",
        display_name="Test Ratio",
        ratio_tickers="NUM / DENOM",
        num_series=num2,
        denom_series=denom2,
        meaning_rising="Up",
        meaning_falling="Down",
    )
    assert profile2["current_value"] == pytest.approx(4.0)  # kept latest 20.0 / 5.0
    assert np.isfinite(profile2["current_value"])
    assert np.isfinite(profile2["ma50"])


def test_spy_fallback_scales_by_10_for_spx_gdp():
    dates = pd.date_range("2026-01-01", periods=20, freq="B")
    spy = pd.Series([560.0] * 20, index=dates)
    indicators = MacroIndicatorCalculator.compute_all_indicators({"SPY": spy}, nominal_gdp=29.5)
    expected = (5600.0 * 0.0085 / 29.5) * 100.0
    assert indicators["SPX_GDP"]["current_value"] == pytest.approx(expected, rel=1e-2)


@pytest.mark.parametrize("bad_gdp", [0.0, -5.0, float("nan"), float("inf")])
def test_invalid_nominal_gdp_fails_closed(bad_gdp):
    dates = pd.date_range("2026-01-01", periods=10, freq="B")
    spx = pd.Series([5500.0] * 10, index=dates)
    with pytest.raises(ValueError, match="nominal_gdp_trillions"):
        MacroIndicatorCalculator.compute_all_indicators({"SPX": spx}, nominal_gdp=bad_gdp)
