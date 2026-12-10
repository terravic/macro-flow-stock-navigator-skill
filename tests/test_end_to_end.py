import json
import numpy as np
import pandas as pd
import pytest

from scripts.run_analysis import run_navigator
from src.data_fetcher import MarketDataFetcher


def _build_offline_market_fixture(ticker: str, lookback_days: int = 60, *, synthetic_fallback: bool = False):
    n = max(lookback_days, 60)
    dates = pd.date_range("2026-01-01", periods=n, freq="B")
    rng_lin = np.linspace(0.0, 1.0, n)

    prices = {
        "SPY": pd.Series(500.0 + 25.0 * rng_lin, index=dates),
        "SPX": pd.Series(5000.0 + 250.0 * rng_lin, index=dates),
        "RSP": pd.Series(160.0 + 4.0 * rng_lin, index=dates),
        "GLD": pd.Series(210.0 - 4.0 * rng_lin, index=dates),
        "QQQ": pd.Series(440.0 + 35.0 * rng_lin, index=dates),
        "IWM": pd.Series(200.0 + 8.0 * rng_lin, index=dates),
        "SPHB": pd.Series(85.0 + 9.0 * rng_lin, index=dates),
        "SPLV": pd.Series(68.0 + 1.5 * rng_lin, index=dates),
        "XLY": pd.Series(180.0 + 12.0 * rng_lin, index=dates),
        "XLP": pd.Series(78.0 + 1.0 * rng_lin, index=dates),
        "VIX": pd.Series(16.0 - 2.5 * rng_lin, index=dates),
        "COPX": pd.Series(74.0 + 6.0 * rng_lin, index=dates),
        "HYG": pd.Series(77.0 + 2.0 * rng_lin, index=dates),
        "LQD": pd.Series(104.0 - 1.0 * rng_lin, index=dates),
        "TIP": pd.Series(106.0 + 1.5 * rng_lin, index=dates),
        "IEF": pd.Series(91.0 - 0.5 * rng_lin, index=dates),
        "XBI": pd.Series(150.0 + 10.0 * rng_lin, index=dates),
        "XLV": pd.Series(179.0 + 2.0 * rng_lin, index=dates),
        "PKG": pd.Series(253.0 + 14.0 * rng_lin, index=dates),
        "VIX9D": pd.Series(15.0 - 2.0 * rng_lin, index=dates),
    }

    base_price = 180.0 if ticker == "GOOG" else 15.0
    target_series = pd.Series(base_price + (base_price * 0.12) * rng_lin, index=dates)
    prices[ticker] = target_series

    fetcher = MarketDataFetcher()
    spot = float(target_series.iloc[-1])
    chain = fetcher._generate_synthetic_option_chain(ticker, spot, 28.0)
    if not synthetic_fallback:
        chain["source"] = "live_yahoo"

    # Build ticker_info cleanly without hitting live network
    original_fetch_opt = fetcher.fetch_option_chain
    original_fetch_prac = fetcher._fetch_practitioner_metrics
    try:
        fetcher.fetch_option_chain = lambda t, s, v: chain
        fetcher._fetch_practitioner_metrics = lambda t: {
            "short_float_pct": 1.85,
            "days_to_cover": 2.1,
            "dark_pool_ratio_pct": None,
            "moc_imbalance": "Unavailable (No Live Feed)",
        }
        ticker_info = fetcher._calculate_ticker_metrics(ticker, target_series, prices["SPY"])
    finally:
        fetcher.fetch_option_chain = original_fetch_opt
        fetcher._fetch_practitioner_metrics = original_fetch_prac

    ticker_info["data_provenance"] = {
        "equity_source": "yahoo_v8",
        "options_source": chain["source"],
        "synthetic_benchmarks": ["PKG"] if synthetic_fallback else [],
        "has_synthetic_data": synthetic_fallback,
    }
    sliced = {k: v.tail(lookback_days) for k, v in prices.items()}
    return sliced, ticker_info


@pytest.fixture(autouse=True)
def _isolate_ambient_proxy_env(monkeypatch):
    """Prevents ambient HTTP(S)_PROXY env vars from polluting mocked offline tests."""
    for var in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        monkeypatch.delenv(var, raising=False)


@pytest.fixture
def mock_market_data(monkeypatch):
    def _fake_fetch(self, ticker: str, lookback_days: int = 120):
        return _build_offline_market_fixture(ticker.upper().strip(), lookback_days=lookback_days)

    monkeypatch.setattr(MarketDataFetcher, "fetch_market_and_ticker_data", _fake_fetch)


def test_end_to_end_markdown(mock_market_data):
    output = run_navigator(ticker="GOOG", lookback_days=60, output_format="markdown")
    assert "# Macro Flow Stock Navigator: GOOG" in output
    assert "Recommended Action" in output
    assert "Macro Cross-Asset Indicators" in output
    assert "Options Volatility & Market Indicators" in output
    assert "Options Selling Playbook: Covered Calls & Cash-Secured Puts" in output
    assert "Covered Call Screener Matrix" in output
    assert "Cash-Secured Put Screener Matrix" in output
    assert "Conservative (0.20Δ)" in output
    assert "Balanced (0.30Δ)" in output
    assert "Aggressive (0.40Δ)" in output
    assert "Executive Finding" in output
    assert "Core Health Pillars" in output
    assert "Action Plan" in output
    assert "Market Microstructure, Whale Order Flow & Practitioner Signals" in output
    assert "Net Dealer Gamma (GEX)" in output
    assert "N/A (No Live Feed)" in output


def test_end_to_end_json(mock_market_data):
    output_json = run_navigator(
        ticker="SOFI",
        lookback_days=60,
        output_format="json",
        shares_held=200,
        cash_available=5000.0,
    )
    data_dict = json.loads(output_json)
    assert data_dict["metadata"]["skill"] == "macro-flow-stock-navigator"
    assert data_dict["metadata"]["version"] == "1.0.0"
    assert data_dict["metadata"]["timestamp"].endswith("+00:00")
    assert data_dict["ticker_info"]["ticker"] == "SOFI"
    assert "decision" in data_dict
    assert "macro_indicators" in data_dict
    assert "unified_synthesis" in data_dict["decision"]
    assert "traffic_light" in data_dict["decision"]["unified_synthesis"]
    assert "short_float_pct" in data_dict["ticker_info"]
    assert data_dict["ticker_info"]["dark_pool_ratio_pct"] is None
    assert "portfolio_positioning" in data_dict
    assert data_dict["portfolio_positioning"]["shares_held"] == 200
    assert data_dict["portfolio_positioning"]["covered_calls"]["contracts"] == 2
    assert data_dict["portfolio_positioning"]["cash_available"] == 5000.0

    # Options Playbook validation
    playbook = data_dict["options_playbook"]
    assert "covered_call_matrix" in playbook
    assert "cash_secured_put_matrix" in playbook
    assert "options_analytics" in playbook
    assert "unusual_activity" in playbook
    assert "options_chain" in playbook

    analytics = playbook["options_analytics"]
    assert "iv_atm" in analytics
    assert "hv_30d" in analytics
    assert "iv_rv_spread" in analytics
    assert "max_pain_strike" in analytics
    assert "expected_move_30d" in analytics


def test_end_to_end_html(mock_market_data):
    output_html = run_navigator(
        ticker="GOOG",
        lookback_days=60,
        output_format="html",
        shares_held=200,
        cash_available=50000.0,
    )
    assert "<!DOCTYPE html>" in output_html
    assert "Macro Flow Stock Navigator: GOOG" in output_html
    assert "Executive Finding" in output_html
    assert "portfolioPositioningSection" in output_html
    assert "Market Microstructure, Whale Gamma &amp; Practitioner Signals" in output_html
    assert "toggleTheme" in output_html
    assert "data-theme=" in output_html
    assert "priceChart" in output_html
    assert "payoffChart" in output_html
    assert "macroRadarChart" in output_html
    assert "focusIndicatorChart" in output_html
    assert "focusVisualizerCard" in output_html
    assert "indicatorChartsGrid" in output_html
    assert "Selling Covered Calls Screener" in output_html
    assert "Selling Cash-Secured Puts Screener" in output_html
    assert "uoaTable" in output_html
    assert "optionsChainTable" in output_html
    assert "setSimulatorStrategy" in output_html
    assert "loadIntoSimulator" in output_html

    # Verify all 14 Multi-Dimensional Macro Indicators have chart canvases in HTML
    macro_keys = [
        "chart_RSP_SPY",
        "chart_GLD_SPX",
        "chart_NDX_SPX",
        "chart_IWM_SPY",
        "chart_SPX_GDP",
        "chart_SPHB_SPLV",
        "chart_XLY_XLP",
        "chart_VIX_SPX",
        "chart_COPX_GLD",
        "chart_HYG_LQD",
        "chart_TIP_IEF",
        "chart_VIX9D_VIX",
        "chart_XBI_XLV",
        "chart_PKG_SPY",
    ]
    for key in macro_keys:
        assert key in output_html

    # Verify DESIGN.md compliance
    assert "DM Sans" in output_html
    assert "Instrument Serif" in output_html
    assert "IBM Plex Mono" in output_html
    assert "tabular-nums" in output_html

    assert 'id="theme-btn-light"' in output_html
    assert 'id="theme-btn-dark"' in output_html
    assert 'id="theme-btn-system"' in output_html
    assert 'data-theme-mode="light"' in output_html
    assert 'data-theme-mode="dark"' in output_html
    assert 'data-theme-mode="system"' in output_html
    assert "prefers-color-scheme: dark" in output_html

    for token in ["#FAFAF9", "#FFFFFF", "#E7E5E4", "#1C1917", "#787774", "#0D0E11", "#16171D", "#292A30", "#ECE8E2", "#9A9895"]:
        assert token in output_html

    for color in ["#0D9488", "#D97706", "#4F46E5", "#059669", "#E11D48"]:
        assert color in output_html

    # 3D, Network (18 nodes = 14 indicators + 4 hubs), Provenance & Incremental Updates
    assert "Interactive Relationship Node Map" in output_html
    assert "18 Nodes &bull; Deterministic" in output_html
    assert "Structural Data Diagram" in output_html
    assert "updateDashboardData" in output_html
    assert "EMPIRICAL DATASET VERIFIED" in output_html


def test_synthetic_fallback_downgrades_provenance_disclosure(monkeypatch):
    monkeypatch.setattr(
        MarketDataFetcher,
        "fetch_market_and_ticker_data",
        lambda self, ticker, lookback_days=120: _build_offline_market_fixture(
            ticker.upper().strip(), lookback_days=lookback_days, synthetic_fallback=True
        ),
    )
    html_out = run_navigator(ticker="GOOG", lookback_days=60, output_format="html")
    assert "PARTIAL / SYNTHETIC FALLBACK" in html_out
    assert "EMPIRICAL DATASET VERIFIED" not in html_out
    assert "Option Chain Explorer (Calibrated Model Fallback)" in html_out

    md_out = run_navigator(ticker="GOOG", lookback_days=60, output_format="markdown")
    assert "Data Provenance Notice (Partial / Synthetic Fallback)" in md_out


@pytest.mark.live
def test_live_yahoo_smoke():
    """Opt-in live Yahoo Finance smoke test (run via `pytest -m live`)."""
    output = run_navigator(ticker="GOOG", lookback_days=60, output_format="summary")
    assert "GOOG" in output
