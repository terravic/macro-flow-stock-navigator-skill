"""Regression tests covering code review findings across data fetching, math, security, packaging, and CLI."""

import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import tomllib
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from unittest.mock import MagicMock

import numpy as np
import pandas as pd
import pytest

from scripts.run_analysis import run_navigator
from src.config import STOCK_ARCHETYPES
from src.data_fetcher import MarketDataFetcher
from src.decision_engine import AlignmentDecisionEngine
from src.renderer import DashboardRenderer

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_occ_option_put_not_misclassified_as_call_for_c_tickers():
    """Regression #5: Tickers containing 'C' (CAT, BAC, COIN, COST) must not classify PUT sweeps as CALL."""
    fetcher = MarketDataFetcher()
    calls = []
    puts = [
        {
            "strike": 315.0,
            "volume": 1200,
            "openInterest": 400,
            "vol_oi_ratio": 3.0,
            "impliedVolatility": 32.0,
            "gamma": 0.02,
            "delta": -0.35,
            "contractSymbol": "CAT270106P00315000",
        },
        {
            "strike": 35.0,
            "volume": 800,
            "openInterest": 200,
            "vol_oi_ratio": 4.0,
            "impliedVolatility": 45.0,
            "gamma": 0.03,
            "delta": -0.25,
            "contractSymbol": "BAC270106P00035000",
        },
    ]
    micro = fetcher._calculate_microstructure_metrics(calls, puts, spot_price=330.0)
    assert len(micro["unusual_whale_flows"]) == 2
    for flow in micro["unusual_whale_flows"]:
        assert flow["type"] == "PUT"
        assert flow["signal"] == "BEARISH HEDGE"


def test_practitioner_metrics_never_fabricates_dark_pool_or_moc(monkeypatch):
    """Regression #2: Practitioner metrics must not fabricate hash(ticker) values when feed is absent."""
    def _fail_session(*args, **kwargs):
        raise OSError("network offline")

    monkeypatch.setattr("requests.Session.get", _fail_session)
    fetcher = MarketDataFetcher()
    m1 = fetcher._fetch_practitioner_metrics("GOOG")
    m2 = fetcher._fetch_practitioner_metrics("NVDA")

    for m in (m1, m2):
        assert m["short_float_pct"] is None
        assert m["days_to_cover"] is None
        assert m["dark_pool_ratio_pct"] is None
        assert "Unavailable" in m["moc_imbalance"]


def test_yfinance_multiindex_dataframe_fallback(monkeypatch):
    """Regression #3: yfinance>=0.2.50 MultiIndex 1-column Close DataFrame must not crash fallback."""
    dates = pd.date_range("2026-01-01", periods=30, freq="B")
    multi_cols = pd.MultiIndex.from_tuples([("Close", "GOOG"), ("Volume", "GOOG")])
    multi_df = pd.DataFrame(
        {"a": np.linspace(170.0, 185.0, 30), "b": np.full(30, 1_000_000)},
        index=dates,
    )
    multi_df.columns = multi_cols

    fake_yf = MagicMock()
    fake_yf.download.return_value = multi_df
    monkeypatch.setitem(sys.modules, "yfinance", fake_yf)

    fetcher = MarketDataFetcher()
    spy_series = pd.Series(np.linspace(500.0, 520.0, 30), index=dates)

    def _fake_api(symbol, range_str="1y"):
        if symbol == "GOOG":
            return None  # force yfinance fallback
        if symbol == "SPY":
            return spy_series
        return spy_series * 0.5

    monkeypatch.setattr(fetcher, "fetch_series_from_api", _fake_api)
    monkeypatch.setattr(fetcher, "fetch_option_chain", lambda t, s, v: fetcher._generate_synthetic_option_chain(t, s, v))
    monkeypatch.setattr(
        fetcher,
        "_fetch_practitioner_metrics",
        lambda t: {"short_float_pct": None, "days_to_cover": None, "dark_pool_ratio_pct": None, "moc_imbalance": "Unavailable (No Live Feed)"},
    )

    prices, ticker_info = fetcher.fetch_market_and_ticker_data("GOOG", lookback_days=20)
    assert len(prices["GOOG"]) == 20  # lookback_days honored
    assert ticker_info["current_price"] == pytest.approx(185.0)
    assert ticker_info["data_provenance"]["equity_source"] == "yfinance"


def test_beta_uses_ddof_1_parity(monkeypatch):
    """Regression #11: Beta calculation uses ddof=1 for both cov and var (no N/(N-1) inflation)."""
    dates = pd.date_range("2026-01-01", periods=20, freq="B")
    spy_rets = np.array([0.01, -0.02, 0.015, -0.005, 0.02, -0.01, 0.008, -0.012, 0.014, -0.007,
                         0.011, -0.016, 0.009, -0.004, 0.018, -0.011, 0.006, -0.009, 0.013])
    spy_prices = pd.Series(100.0 * np.concatenate([[1.0], np.cumprod(1.0 + spy_rets)]), index=dates)
    # Exact 2.0x returns relative to SPY
    target_prices = pd.Series(100.0 * np.concatenate([[1.0], np.cumprod(1.0 + 2.0 * spy_rets)]), index=dates)

    fetcher = MarketDataFetcher()
    monkeypatch.setattr(fetcher, "fetch_option_chain", lambda t, s, v: fetcher._generate_synthetic_option_chain(t, s, v))
    monkeypatch.setattr(
        fetcher,
        "_fetch_practitioner_metrics",
        lambda t: {"short_float_pct": None, "days_to_cover": None, "dark_pool_ratio_pct": None, "moc_imbalance": "Unavailable (No Live Feed)"},
    )
    info = fetcher._calculate_ticker_metrics("TEST", target_prices, spy_prices)
    assert info["beta"] == pytest.approx(2.0, abs=0.01)


def test_fetch_series_utc_timestamps_and_deduplication(monkeypatch):
    """Regression #10: Yahoo v8 timestamps convert in UTC and deduplicate same-day bars keeping latest."""
    # Two bars on 2026-01-05 UTC (close + intraday live quote) and one on 2026-01-06 UTC
    ts1 = int(datetime(2026, 1, 5, 14, 30, tzinfo=timezone.utc).timestamp())
    ts2 = int(datetime(2026, 1, 5, 21, 0, tzinfo=timezone.utc).timestamp())
    ts3 = int(datetime(2026, 1, 6, 21, 0, tzinfo=timezone.utc).timestamp())

    fake_resp = MagicMock()
    fake_resp.status_code = 200
    fake_resp.json.return_value = {
        "chart": {
            "result": [
                {
                    "timestamp": [ts1, ts2, ts3],
                    "indicators": {"quote": [{"close": [100.0, 102.5, 105.0]}]},
                }
            ]
        }
    }
    captured = {}

    def _fake_get(url, params=None, headers=None, timeout=None):
        captured["url"] = url
        captured["params"] = params
        return fake_resp

    monkeypatch.setattr("requests.get", _fake_get)
    fetcher = MarketDataFetcher()
    series = fetcher.fetch_series_from_api("BRK/B", range_str="1y")

    # Verify slash is percent-encoded (safe="") and query params are passed via params=
    assert "BRK%2FB" in captured["url"]
    assert "?" not in captured["url"]
    assert captured["params"] == {"range": "1y", "interval": "1d"}

    assert series is not None
    assert not series.index.has_duplicates
    assert list(series.index.strftime("%Y-%m-%d")) == ["2026-01-05", "2026-01-06"]
    assert series.iloc[0] == pytest.approx(102.5)  # kept last bar on duplicate date


def test_select_target_expiration_prefers_30_to_45_dte():
    """Regression #15: Option expiry picker selects 30-45 DTE over nearest 2 DTE weekly."""
    now_ts = int(datetime.now(timezone.utc).timestamp())
    exp_2d = now_ts + 2 * 86400
    exp_9d = now_ts + 9 * 86400
    exp_34d = now_ts + 34 * 86400
    exp_62d = now_ts + 62 * 86400

    chosen = MarketDataFetcher._select_target_expiration([exp_2d, exp_9d, exp_34d, exp_62d])
    assert chosen == exp_34d


def test_html_xss_escaping_and_sse_same_origin_guard():
    """Regression #6: Untrusted ticker/fields cannot break out of HTML or <script>, and ?sse= is validated."""
    evil_ticker = "</script><script>alert(1)</script>"
    ticker_info = {
        "ticker": evil_ticker,
        "current_price": 100.0,
        "change_pct": 1.0,
        "last_trade_date": "2026-05-01",
        "ma50": 95.0,
        "diff_ma50_pct": 5.2,
        "ma200": 90.0,
        "diff_ma200_pct": 11.1,
        "rsi_14": 55.0,
        "historical_vol_30d": 25.0,
        "beta": 1.1,
        "archetype_key": "MEGA_CAP_TECH",
        "archetype_name": "<b>Evil</b>",
        "archetype_desc": "<img src=x onerror=alert(1)>",
        "short_float_pct": None,
        "days_to_cover": None,
        "dark_pool_ratio_pct": None,
        "moc_imbalance": "<script>alert(2)</script>",
        "price_history": {"dates": ["2026-05-01"], "prices": [100.0], "ma50": [95.0], "ma200": [90.0]},
        "options_data": {"source": "live_yahoo", "calls": [], "puts": [], "selected_dte": 30},
    }
    decision = AlignmentDecisionEngine.evaluate(ticker_info, {})
    html_out = DashboardRenderer.render_html(ticker_info, {}, decision)

    assert "<script>alert(1)</script>" not in html_out
    assert "<script>alert(2)</script>" not in html_out
    assert "<img src=x onerror=alert(1)>" not in html_out
    assert "\\u003c/script\\u003e\\u003cscript\\u003ealert(1)\\u003c/script\\u003e" in html_out
    assert "&lt;/script&gt;&lt;script&gt;alert(1)&lt;/script&gt;" in html_out

    # Verify DOM XSS mitigations in JS
    assert '!sseUrl.startsWith("/") || sseUrl.startsWith("//")' in html_out
    assert "container.innerHTML" not in html_out
    assert "svg.innerHTML" not in html_out
    assert "createElementNS" in html_out


def test_pyproject_setuptools_package_discovery_preserves_src():
    """Regression #7: pyproject.toml must declare [tool.setuptools.packages.find] preserving src/."""
    with open(REPO_ROOT / "pyproject.toml", "rb") as f:
        data = tomllib.load(f)

    find_cfg = data["tool"]["setuptools"]["packages"]["find"]
    assert find_cfg["where"] == ["."]
    assert "src*" in find_cfg["include"]
    assert "scripts*" in find_cfg["include"]

    # Ensure build requirement is reasonable (not unreleased 84.1.0)
    reqs = data["build-system"]["requires"]
    assert any("setuptools>=77" in r for r in reqs)


@pytest.mark.parametrize(
    "kwargs,match",
    [
        ({"ticker": ""}, "Invalid --ticker"),
        ({"ticker": "../etc/passwd"}, "Invalid --ticker"),
        ({"ticker": "</script>"}, "Invalid --ticker"),
        ({"lookback_days": 0}, "--lookback"),
        ({"lookback_days": -10}, "--lookback"),
        ({"nominal_gdp": 0.0}, "--gdp"),
        ({"nominal_gdp": -1.0}, "--gdp"),
        ({"nominal_gdp": float("nan")}, "--gdp"),
        ({"nominal_gdp": float("inf")}, "--gdp"),
        ({"shares_held": -1}, "--shares"),
        ({"cash_available": -50.0}, "--cash"),
        ({"cash_available": float("nan")}, "--cash"),
        ({"output_file": ""}, "--output"),
        ({"output_file": "   "}, "--output"),
    ],
)
def test_cli_boundary_validation_fails_closed(kwargs, match):
    """Regression #9: Invalid CLI inputs must fail closed before network calls."""
    with pytest.raises(ValueError, match=match):
        run_navigator(**kwargs)


def test_cli_exits_nonzero_on_empty_output_and_handles_cp1252_utf8(tmp_path, monkeypatch):
    """Regression #8 & #9: CLI exits 2 on --output '' and writes UTF-8 cleanly even under cp1252."""
    env = dict(os.environ, PYTHONIOENCODING="cp1252")
    proc = subprocess.run(
        [sys.executable, str(REPO_ROOT / "scripts" / "run_analysis.py"), "--ticker", "GOOG", "--output", ""],
        capture_output=True,
        text=True,
        env=env,
    )
    assert proc.returncode == 2
    assert "--output" in proc.stderr

    # Verify UTF-8 output file writing and cross-drive relpath fallback
    out_file = tmp_path / "report.md"
    monkeypatch.setattr(os.path, "relpath", lambda *a, **k: (_ for _ in ()).throw(ValueError("different drives")))

    from tests.test_end_to_end import _build_offline_market_fixture

    monkeypatch.setattr(
        MarketDataFetcher,
        "fetch_market_and_ticker_data",
        lambda self, ticker, lookback_days=120: _build_offline_market_fixture(ticker, lookback_days),
    )
    rendered = run_navigator(ticker="GOOG", lookback_days=60, output_format="markdown", output_file=str(out_file))
    written = out_file.read_text(encoding="utf-8")
    assert written == rendered
    assert "Δ" in written and "σ" in written and "—" in written


def test_timestamps_use_real_utc_timezone(monkeypatch):
    """Regression #17: Rendered timestamps use timezone-aware UTC (not naive local time)."""
    fixed_utc = datetime(2026, 6, 15, 18, 30, 45, tzinfo=timezone.utc)

    class _FakeDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            assert tz is timezone.utc, "Renderer must call datetime.now(timezone.utc), not naive datetime.now()"
            return fixed_utc

    monkeypatch.setattr("src.renderer.datetime", _FakeDatetime)
    ticker_info = {
        "ticker": "GOOG",
        "current_price": 180.0,
        "change_pct": 1.0,
        "last_trade_date": "2026-06-15",
        "options_data": {"source": "live_yahoo", "calls": [], "puts": [], "selected_dte": 30},
    }
    decision = AlignmentDecisionEngine.evaluate(ticker_info, {})

    md = DashboardRenderer.render_markdown(ticker_info, {}, decision)
    assert "2026-06-15 18:30 UTC" in md

    js = json.loads(DashboardRenderer.render_json(ticker_info, {}, decision))
    assert js["metadata"]["timestamp"] == "2026-06-15T18:30:45+00:00"

    ht = DashboardRenderer.render_html(ticker_info, {}, decision)
    assert "2026-06-15 18:30:45 UTC" in ht


def test_tip_ief_weights_align_with_docs():
    """Regression #13: Rising TIP/IEF (falling real yields / pricing power) is positive for growth/tech."""
    assert STOCK_ARCHETYPES["MEGA_CAP_TECH"]["indicator_weights"]["TIP_IEF"] > 0
    assert STOCK_ARCHETYPES["HIGH_BETA_GROWTH"]["indicator_weights"]["TIP_IEF"] > 0
    assert STOCK_ARCHETYPES["DEFENSIVE_VALUE"]["indicator_weights"]["TIP_IEF"] < 0


def _extract_inline_scripts(html_text: str) -> list[str]:
    class _Parser(HTMLParser):
        def __init__(self):
            super().__init__()
            self.in_script = False
            self.skip = False
            self.scripts: list[str] = []
            self.buf: list[str] = []

        def handle_starttag(self, tag, attrs):
            if tag.lower() == "script":
                ad = {k.lower(): (v or "") for k, v in attrs}
                self.in_script = True
                self.skip = ("src" in ad) or ad.get("type", "").lower() in ("application/json", "text/plain")
                self.buf = []

        def handle_endtag(self, tag):
            if tag.lower() == "script" and self.in_script:
                if not self.skip:
                    self.scripts.append("".join(self.buf))
                self.in_script = False
                self.skip = False
                self.buf = []

        def handle_data(self, data):
            if self.in_script and not self.skip:
                self.buf.append(data)

    p = _Parser()
    p.feed(html_text)
    return p.scripts


def test_generated_html_js_syntax_sse_origin_and_onclick_escaping():
    """Regression: render_html JS must parse cleanly, block backslash/tab SSE bypasses, and avoid inline onclick JS injection."""
    ticker_info = {
        "ticker": "GOOG",
        "current_price": 180.0,
        "change_pct": 1.0,
        "last_trade_date": "2026-06-15",
        "price_history": {"dates": ["2026-06-15"], "prices": [180.0], "ma50": [175.0], "ma200": [165.0]},
        "options_data": {"source": "live_yahoo", "calls": [], "puts": [], "selected_dte": 30},
    }
    evil_key = "BAD');alert(1);//"
    indicators = {
        evil_key: {
            "id": evil_key,
            "display_name": "Test",
            "ratio_tickers": "A / B",
            "current_value": 1.2,
            "ma50": 1.1,
            "diff_ma50_pct": 9.1,
            "ma50_status": "Above (+9.10%)",
            "slope_pct": 0.2,
            "trend_signal": "Rising",
            "percentile_90d": 75.0,
            "raw_sentiment_score": 1.5,
            "market_meaning": "Rising",
            "history": [1.0, 1.1, 1.15, 1.18, 1.2],
            "history_dates": ["2026-06-09", "2026-06-10", "2026-06-11", "2026-06-12", "2026-06-15"],
            "history_ma50": [1.0, 1.05, 1.08, 1.1, 1.1],
        }
    }
    decision = AlignmentDecisionEngine.evaluate(ticker_info, indicators)
    html_out = DashboardRenderer.render_html(ticker_info, indicators, decision)

    # Must not interpolate indicator key into JS string inside onclick attribute
    assert "selectFocusIndicator('BAD" not in html_out
    assert "selectFocusIndicator(this.dataset.key)" in html_out

    # Must enforce WHATWG URL origin equality and reject backslashes/control chars
    assert "parsedSse.origin !== window.location.origin" in html_out
    assert r"/[\x00-\x1f\\]/.test(sseUrl)" in html_out

    scripts = _extract_inline_scripts(html_out)
    assert len(scripts) == 1
    if shutil.which("node"):
        with tempfile.TemporaryDirectory() as td:
            js_path = Path(td) / "dashboard.js"
            js_path.write_text(scripts[0], encoding="utf-8")
            res = subprocess.run(["node", "--check", str(js_path)], capture_output=True, text=True)
            assert res.returncode == 0, f"Generated JS syntax error:\n{res.stderr}"


def test_committed_html_dashboards_are_xss_hardened_and_valid_js():
    """Regression: committed HTML dashboards must stay synced without innerHTML sinks or unvalidated ?sse=."""
    html_files = [
        REPO_ROOT / "dashboard.html",
        REPO_ROOT / "templates" / "dashboard_template.html",
        REPO_ROOT / "sample_data" / "sample_dashboard_GOOG.html",
        REPO_ROOT / "sample_data" / "sample_dashboard_NVDA.html",
        REPO_ROOT / "sample_data" / "sample_dashboard_SOFI.html",
    ]
    node_bin = shutil.which("node")
    with tempfile.TemporaryDirectory() as td:
        for html_file in html_files:
            content = html_file.read_text(encoding="utf-8")
            assert "container.innerHTML" not in content, f"{html_file} still uses container.innerHTML"
            assert "svg.innerHTML" not in content, f"{html_file} still uses svg.innerHTML"
            assert "parsedSse.origin !== window.location.origin" in content, f"{html_file} missing SSE origin guard"
            if node_bin:
                scripts = _extract_inline_scripts(content)
                assert scripts, f"{html_file} missing inline script"
                for idx, js in enumerate(scripts):
                    js_path = Path(td) / f"{html_file.stem}_{idx}.js"
                    js_path.write_text(js, encoding="utf-8")
                    res = subprocess.run([node_bin, "--check", str(js_path)], capture_output=True, text=True)
                    assert res.returncode == 0, f"{html_file} script#{idx} JS syntax error:\n{res.stderr}"


@pytest.mark.parametrize("spot", [12.4, 12.0, 10.0, 5.0, 1.5, 0.5])
def test_synthetic_option_chain_handles_low_price_stocks(spot):
    """Regression: stocks trading <= $12.49 must not crash Black-Scholes with zero/negative strikes."""
    fetcher = MarketDataFetcher()
    chain = fetcher._generate_synthetic_option_chain("F", spot, 35.0)
    assert chain["calls"] and chain["puts"]
    for contract in chain["calls"] + chain["puts"]:
        assert contract["strike"] > 0
        assert math.isfinite(contract["mid"])
        assert math.isfinite(contract["delta"])
        assert math.isfinite(contract["gamma"])


def test_screen_cash_secured_puts_handles_zero_strike_without_crash():
    """Regression: malformed zero-strike put contract must not raise ZeroDivisionError."""
    puts = [{"strike": 0.0, "mid": 0.5, "delta": -0.30, "theta": -0.02}]
    matrix = AlignmentDecisionEngine._screen_cash_secured_puts(puts, spot=100.0, dte=30)
    assert matrix["balanced"]["annualized_roc"] == 0.0
