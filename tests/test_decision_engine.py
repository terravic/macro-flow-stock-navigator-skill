import pytest
from src.decision_engine import AlignmentDecisionEngine
from src.data_fetcher import MarketDataFetcher

def test_archetype_lookup_and_heuristics():
    fetcher = MarketDataFetcher()
    assert fetcher._classify_archetype("GOOG", 1.2, 25.0) == "MEGA_CAP_TECH"
    assert fetcher._classify_archetype("SOFI", 1.9, 45.0) == "HIGH_BETA_GROWTH"
    assert fetcher._classify_archetype("JNJ", 0.6, 15.0) == "DEFENSIVE_VALUE"
    assert fetcher._classify_archetype("CAT", 1.2, 25.0) == "CYCLICAL_INDUSTRIAL"

    # Dynamic heuristics for unlisted tickers
    assert fetcher._classify_archetype("RANDOM_SPECULATIVE", 2.2, 55.0) == "HIGH_BETA_GROWTH"
    assert fetcher._classify_archetype("RANDOM_DEFENSIVE", 0.5, 14.0) == "DEFENSIVE_VALUE"

def test_evaluate_decision_engine():
    ticker_info = {
        "ticker": "GOOG",
        "current_price": 180.0,
        "change_pct": 1.5,
        "ma50": 172.0,
        "diff_ma50_pct": 4.65,
        "ma200": 160.0,
        "diff_ma200_pct": 12.5,
        "rsi_14": 62.0,
        "historical_vol_30d": 24.0,
        "beta": 1.25,
        "archetype_key": "MEGA_CAP_TECH",
        "archetype_name": "Mega-Cap Tech / High Quality Growth",
        "archetype_desc": "Dominant market leaders"
    }

    mock_indicators = {
        "NDX_SPX": {"display_name": "Tech Momentum", "ratio_tickers": "NDX/SPX", "raw_sentiment_score": 1.5, "trend_signal": "Strong Rising", "market_meaning": "Tech leading"},
        "RSP_SPY": {"display_name": "Breadth", "ratio_tickers": "RSP/SPY", "raw_sentiment_score": -1.0, "trend_signal": "Falling", "market_meaning": "Concentration"},
        "GLD_SPX": {"display_name": "Gold/SPX", "ratio_tickers": "GLD/SPX", "raw_sentiment_score": -1.0, "trend_signal": "Falling", "market_meaning": "Risk on"},
        "SPHB_SPLV": {"display_name": "High Beta", "ratio_tickers": "SPHB/SPLV", "raw_sentiment_score": 1.0, "trend_signal": "Rising", "market_meaning": "Risk appetite"},
        "VIX_SPX": {"display_name": "VIX/SPX", "ratio_tickers": "VIX/SPX", "raw_sentiment_score": -1.5, "trend_signal": "Falling", "market_meaning": "Low fear"},
    }

    decision = AlignmentDecisionEngine.evaluate(ticker_info, mock_indicators)

    assert decision["ticker"] == "GOOG"
    assert decision["macro_regime"]["name"] == "Mega-Cap Tech Leadership (Narrow Concentration)"
    assert "stock_signal" in decision
    assert "signal_badge" in decision
    assert "alignment_score" in decision
    assert "options_playbook" in decision
    assert "tactical_execution" in decision["options_playbook"]
    assert "recommended_delta" in decision["options_playbook"]["tactical_execution"]
    assert "optimal_strike" in decision["options_playbook"]["tactical_execution"]

    # Unified synthesis validation
    assert "unified_synthesis" in decision
    synth = decision["unified_synthesis"]
    assert "traffic_light" in synth
    assert synth["traffic_light"] in ["GREEN LIGHT", "YELLOW LIGHT", "RED LIGHT"]
    assert "verdict_headline" in synth
    assert "pillars" in synth
    assert "real_economy" in synth["pillars"]
    assert "borrowing_health" in synth["pillars"]
    assert "crowd_mood" in synth["pillars"]
    assert "smart_money" in synth["pillars"]
    assert "plain_dollar_action" in synth
    assert "headline" in synth["plain_dollar_action"]
    assert "steps" in synth["plain_dollar_action"]
    assert len(synth["plain_dollar_action"]["steps"]) >= 2


def test_action_plan_uses_option_mid_not_fabricated_2pct():
    """Regression #1: Executive Finding must read 'mid', not nonexistent 'premium' (2% of spot)."""
    calls = [
        {"strike": 225.0, "bid": 0.90, "ask": 0.94, "mid": 0.92, "lastPrice": 0.92, "delta": 0.30, "theta": -0.05, "volume": 500, "openInterest": 1000, "vol_oi_ratio": 0.5, "impliedVolatility": 35.0, "inTheMoney": False},
    ]
    puts = [
        {"strike": 210.0, "bid": 0.79, "ask": 0.83, "mid": 0.81, "lastPrice": 0.81, "delta": -0.30, "theta": -0.05, "volume": 500, "openInterest": 1000, "vol_oi_ratio": 0.5, "impliedVolatility": 35.0, "inTheMoney": False},
    ]
    base_ticker = {
        "ticker": "NVDA",
        "current_price": 217.63,
        "change_pct": 1.0,
        "ma50": 200.0,
        "diff_ma50_pct": 8.8,
        "ma200": 180.0,
        "diff_ma200_pct": 20.9,
        "rsi_14": 58.0,
        "historical_vol_30d": 35.0,
        "beta": 1.6,
        "archetype_key": "MEGA_CAP_TECH",
        "archetype_name": "Mega-Cap Tech / High Quality Growth",
        "archetype_desc": "Dominant market leaders",
        "options_data": {
            "source": "live_yahoo",
            "selected_expiration": "2026-05-15",
            "selected_dte": 30,
            "implied_volatility_atm": 36.0,
            "gamma_regime": "POSITIVE GAMMA",
            "gamma_flip_strike": 205.0,
            "calls": calls,
            "puts": puts,
        },
    }
    bullish_ind = {
        "NDX_SPX": {"display_name": "Tech", "ratio_tickers": "NDX/SPX", "raw_sentiment_score": 1.5, "trend_signal": "Strong Rising", "market_meaning": "Tech leading"},
    }
    decision_bull = AlignmentDecisionEngine.evaluate(base_ticker, bullish_ind)
    # 0.81 * 100 = 81 (NOT round(217.63 * 0.02, 2) * 100 = 435)
    assert decision_bull["unified_synthesis"]["plain_dollar_action"]["cash_collected_dollars"] == 81

    # Bearish path uses covered call balanced mid (0.92 * 100 = 92)
    bearish_ticker = dict(base_ticker, diff_ma50_pct=-10.0, diff_ma200_pct=-10.0)
    bearish_ticker["options_data"] = dict(base_ticker["options_data"], gamma_regime="NEGATIVE GAMMA")
    bearish_ind = {
        "NDX_SPX": {"display_name": "Tech", "ratio_tickers": "NDX/SPX", "raw_sentiment_score": -1.5, "trend_signal": "Strong Falling", "market_meaning": "Tech lagging"},
    }
    decision_bear = AlignmentDecisionEngine.evaluate(bearish_ticker, bearish_ind)
    assert decision_bear["unified_synthesis"]["plain_dollar_action"]["cash_collected_dollars"] == 92


def test_options_chain_slices_near_atm_strikes_sorted_ascending():
    """Regression #4: live ascending chains must slice 15 strikes centered around spot, not lowest 15."""
    spot = 281.75
    strikes = [180.0 + i * 5.0 for i in range(50)]  # 180 .. 425
    calls = [{"strike": k, "mid": 5.0, "delta": 0.5, "theta": -0.05, "volume": 100, "openInterest": 200, "impliedVolatility": 30.0} for k in strikes]
    puts = [{"strike": k, "mid": 5.0, "delta": -0.5, "theta": -0.05, "volume": 100, "openInterest": 200, "impliedVolatility": 30.0} for k in strikes]

    ticker_info = {
        "ticker": "GOOG",
        "current_price": spot,
        "change_pct": 0.5,
        "ma50": 270.0,
        "diff_ma50_pct": 4.3,
        "ma200": 250.0,
        "diff_ma200_pct": 12.7,
        "rsi_14": 55.0,
        "historical_vol_30d": 25.0,
        "beta": 1.2,
        "archetype_key": "MEGA_CAP_TECH",
        "archetype_name": "Mega-Cap Tech / High Quality Growth",
        "archetype_desc": "Dominant market leaders",
        "options_data": {
            "source": "live_yahoo",
            "selected_expiration": "2026-05-15",
            "selected_dte": 35,
            "implied_volatility_atm": 28.0,
            "calls": calls,
            "puts": puts,
        },
    }
    decision = AlignmentDecisionEngine.evaluate(ticker_info, {})
    chain = decision["options_playbook"]["options_chain"]
    call_strikes = [c["strike"] for c in chain["calls"]]
    put_strikes = [p["strike"] for p in chain["puts"]]

    assert len(call_strikes) == 15
    assert len(put_strikes) == 15
    assert call_strikes == sorted(call_strikes)
    assert put_strikes == sorted(put_strikes)
    # Must include ATM and OTM calls above spot (281.75)
    assert any(k >= spot for k in call_strikes)
    assert any(k <= spot for k in call_strikes)
    assert 280.0 in call_strikes and 285.0 in call_strikes
