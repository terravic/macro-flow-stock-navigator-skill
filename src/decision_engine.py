"""
Decision Engine & Alignment Matrix.
Evaluates macro indicator conditions against stock archetypes, determines market regimes,
and outputs stock signals and tactical option playbooks.
"""

import heapq
import math
from typing import Dict, List, Any, Tuple

from src.config import (
    STOCK_ARCHETYPES,
    ALIGNMENT_THRESHOLDS,
    OPTIONS_RULES,
)

_DELTA_TIERS = (
    ("conservative", 0.20),
    ("balanced", 0.30),
    ("aggressive", 0.40),
)


def _clamp(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, value))


def _num(value: Any, default: float) -> float:
    if value is None or isinstance(value, bool):
        return default
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return default
    return parsed if math.isfinite(parsed) else default


class AlignmentDecisionEngine:
    """
    Synthesizes macro indicators, archetype sensitivities, and technicals
    into actionable stock signals and option execution blueprints.
    """

    @classmethod
    def evaluate(
        cls,
        ticker_info: Dict[str, Any],
        indicators: Dict[str, Dict[str, Any]]
    ) -> Dict[str, Any]:
        """
        Executes full decision alignment workflow.
        """
        raw_archetype_key = ticker_info.get("archetype_key", "MEGA_CAP_TECH")
        archetype_key = raw_archetype_key if raw_archetype_key in STOCK_ARCHETYPES else "MEGA_CAP_TECH"
        archetype = STOCK_ARCHETYPES[archetype_key]
        weights = archetype["indicator_weights"]

        alignment_score, favorable_forces, hostile_forces = cls._compute_alignment_score(indicators, weights)
        macro_regime = cls._determine_macro_regime(indicators)
        stock_signal, signal_badge, conviction = cls._determine_stock_signal(alignment_score, ticker_info)
        options_playbook = cls._build_options_playbook(
            ticker_info=ticker_info,
            alignment_score=alignment_score,
            hostile_forces=hostile_forces,
        )
        unified_synthesis = cls._build_unified_synthesis(
            ticker_info=ticker_info,
            indicators=indicators,
            alignment_score=alignment_score,
            options_playbook=options_playbook,
        )

        return {
            "ticker": ticker_info["ticker"],
            "archetype_key": archetype_key,
            "archetype_name": archetype["name"],
            "macro_regime": macro_regime,
            "alignment_score": round(alignment_score, 1),
            "alignment_gauge": cls._format_gauge(alignment_score),
            "stock_signal": stock_signal,
            "signal_badge": signal_badge,
            "conviction": conviction,
            "favorable_forces": favorable_forces,
            "hostile_forces": hostile_forces,
            "options_playbook": options_playbook,
            "unified_synthesis": unified_synthesis,
        }

    @classmethod
    def _compute_alignment_score(
        cls,
        indicators: Dict[str, Dict[str, Any]],
        weights: Dict[str, float]
    ) -> Tuple[float, List[Dict[str, Any]], List[Dict[str, Any]]]:
        """
        Calculates weighted alignment score (-100 to +100) and separates favorable vs hostile forces.
        """
        weighted_sum = 0.0
        total_weight = 0.0
        favorable_forces: List[Dict[str, Any]] = []
        hostile_forces: List[Dict[str, Any]] = []

        for ind_id, ind_data in indicators.items():
            if ind_id not in weights:
                continue
            w = weights[ind_id]
            raw_score = ind_data.get("raw_sentiment_score", 0.0)
            impact = raw_score * w
            weighted_sum += impact
            total_weight += abs(w)

            force_item = {
                "indicator": ind_data.get("display_name", ind_id),
                "ratio": ind_data.get("ratio_tickers", ind_id),
                "trend": ind_data.get("trend_signal", ""),
                "impact_score": round(impact, 2),
                "meaning": ind_data.get("market_meaning", ""),
            }

            if impact > 0.3:
                force_item["status"] = "Tailwind"
                favorable_forces.append(force_item)
            elif impact < -0.3:
                force_item["status"] = "Headwind"
                hostile_forces.append(force_item)

        max_possible = total_weight * 2.0
        raw_normalized = (weighted_sum / max_possible * 100.0) if max_possible > 0 else 0.0
        normalized_score = _clamp(raw_normalized, -100.0, 100.0)

        favorable_forces.sort(key=lambda x: x["impact_score"], reverse=True)
        hostile_forces.sort(key=lambda x: x["impact_score"])

        return normalized_score, favorable_forces, hostile_forces

    @classmethod
    def _determine_macro_regime(cls, indicators: Dict[str, Dict[str, Any]]) -> Dict[str, str]:
        """
        Classifies the broader macroeconomic market regime.
        """
        ndx_trend = indicators.get("NDX_SPX", {}).get("trend_signal", "")
        rsp_trend = indicators.get("RSP_SPY", {}).get("trend_signal", "")
        gld_trend = indicators.get("GLD_SPX", {}).get("trend_signal", "")
        sphb_trend = indicators.get("SPHB_SPLV", {}).get("trend_signal", "")
        vix_trend = indicators.get("VIX_SPX", {}).get("trend_signal", "")

        if "Rising" in gld_trend and "Falling" in sphb_trend:
            return {
                "name": "Risk-Off Defensive Flight",
                "badge": "Defensive Flight",
                "summary": "Capital is rotating into defensive assets, gold, and low-volatility shelters.",
            }
        if "Rising" in ndx_trend and "Falling" in rsp_trend:
            return {
                "name": "Mega-Cap Tech Leadership (Narrow Concentration)",
                "badge": "Mega-Cap Tech Dominance",
                "summary": "Nasdaq and mega-cap leaders driving performance while broad equal-weight breadth lags.",
            }
        if "Rising" in rsp_trend and "Rising" in sphb_trend:
            return {
                "name": "Broad Market Risk-On Expansion",
                "badge": "Broad Risk-On Expansion",
                "summary": "Healthy market breadth with broad participation across cyclicals and high-beta growth.",
            }
        if "Rising" in vix_trend and "Falling" in ndx_trend:
            return {
                "name": "Market De-Risking / Volatility Expansion",
                "badge": "Volatility Expansion",
                "summary": "Fear index is elevating; option premiums are expanding as market hedges downside.",
            }
        return {
            "name": "Consolidation / Sector Rotation",
            "badge": "Balanced Rotation",
            "summary": "Cross-current rotation between sectors; market breadth is mixed.",
        }

    @classmethod
    def _determine_stock_signal(
        cls,
        score: float,
        ticker_info: Dict[str, Any]
    ) -> Tuple[str, str, str]:
        """
        Determines the stock action signal and conviction level.
        """
        diff_ma50 = _num(ticker_info.get("diff_ma50_pct"), 0.0)
        rsi = _num(ticker_info.get("rsi_14"), 50.0)

        if score >= ALIGNMENT_THRESHOLDS["STRONG_BUY"]:
            if diff_ma50 >= -2.0 and rsi < 72:
                return "STRONG BUY", "STRONG BUY", "High"
            return "ACCUMULATE / BUY ON DIPS", "BUY ON DIPS", "Medium"
        if score >= ALIGNMENT_THRESHOLDS["ACCUMULATE"]:
            return "ACCUMULATE / BUY", "ACCUMULATE", "Medium-High"
        if score >= ALIGNMENT_THRESHOLDS["NEUTRAL_LOW"]:
            return "NEUTRAL / RANGING", "NEUTRAL (RANGING)", "Moderate"
        if score >= ALIGNMENT_THRESHOLDS["REDUCE"]:
            return "REDUCE / TIGHTEN STOPS", "REDUCE / TRIM", "Medium"
        return "SELL / PROTECT / AVOID", "PROTECT / SELL", "High"

    @staticmethod
    def _select_tactical_execution(
        *,
        price: float,
        dte: int,
        expiration: str,
        cc_matrix: Dict[str, Any],
        csp_matrix: Dict[str, Any],
        is_bullish: bool,
        is_bearish: bool,
        is_high_vol: bool,
    ) -> Dict[str, str]:
        if is_bullish or (is_high_vol and not is_bearish):
            rule = OPTIONS_RULES["CASH_SECURED_PUTS"]
            strategy = "Cash-Secured Puts (CSP) / Discount Accumulation"
            rationale = (
                "Favorable macro alignment & elevated put skew offer attractive premium "
                "to acquire stock at a discount or generate high-yield collateral cashflow."
            )
            best_csp = csp_matrix.get("balanced", {})
            strike_val = best_csp.get("strike", round(price * 0.92, 2))
            optimal_strike = (
                f"${strike_val:.2f} (~{best_csp.get('otm_pct', 8.0):.1f}% OTM, "
                f"net cost ${best_csp.get('net_cost_basis', strike_val):.2f})"
            )
            est_yield = f"{best_csp.get('annualized_roc', 18.5):.1f}% Annualized Return on Collateral (ROC)"
        elif is_bearish:
            rule = OPTIONS_RULES["COVERED_CALLS"]
            strategy = "Covered Calls / Defensive Cashflow Overlay"
            rationale = (
                "Hostile macro regime favors aggressive short call premium collection "
                "to generate defensive income and hedge downside valuation drift."
            )
            best_cc = cc_matrix.get("aggressive", {})
            strike_val = best_cc.get("strike", round(price * 1.03, 2))
            optimal_strike = f"${strike_val:.2f} (~{best_cc.get('otm_pct', 3.0):.1f}% OTM above resistance)"
            est_yield = f"{best_cc.get('yield_unassigned', 22.0):.1f}% Annualized Cash Flow Yield"
        else:
            rule = OPTIONS_RULES["COVERED_CALLS"]
            strategy = "Covered Calls / Systematic Income Harvest"
            rationale = (
                "Neutral macro consolidation. Monetize sideways range by selling OTM "
                "upside call premium while maintaining stock upside participation."
            )
            best_cc = cc_matrix.get("balanced", {})
            strike_val = best_cc.get("strike", round(price * 1.06, 2))
            optimal_strike = f"${strike_val:.2f} (~{best_cc.get('otm_pct', 6.0):.1f}% OTM above resistance)"
            est_yield = f"{best_cc.get('yield_unassigned', 15.5):.1f}% Annualized Cash Flow Yield"

        return {
            "strategy": strategy,
            "rationale": rationale,
            "recommended_delta": rule["target_delta"],
            "optimal_strike": optimal_strike,
            "target_dte": f"{dte} DTE ({expiration})",
            "estimated_annualized_yield": est_yield,
            "profit_target": rule["profit_target"],
            "stop_loss_rule": rule["stop_loss"],
            "ideal_condition": rule["ideal_condition"],
        }

    @staticmethod
    def _select_nearest_contracts(
        contracts: List[Dict[str, Any]],
        spot: float,
        limit: int = 15,
    ) -> List[Dict[str, Any]]:
        nearest = heapq.nsmallest(limit, contracts, key=lambda c: abs(_num(c.get("strike"), 0.0) - spot))
        nearest.sort(key=lambda c: _num(c.get("strike"), 0.0))
        return nearest

    @classmethod
    def _build_options_playbook(
        cls,
        ticker_info: Dict[str, Any],
        alignment_score: float,
        hostile_forces: List[Dict[str, Any]]
    ) -> Dict[str, Any]:
        """
        Generates tactical option strategies tailored to macro alignment and ticker volatility,
        with deep focus on Selling Covered Calls and Selling Cash-Secured Puts.
        """
        price = _num(ticker_info.get("current_price"), 100.0)
        vol = _num(ticker_info.get("historical_vol_30d"), 30.0)
        rsi = _num(ticker_info.get("rsi_14"), 50.0)
        options_data = ticker_info.get("options_data") or {}

        calls = options_data.get("calls") or []
        puts = options_data.get("puts") or []
        dte = int(_num(options_data.get("selected_dte"), 30))

        analytics = cls._analyze_options_chain(ticker_info, options_data)
        cc_matrix = cls._screen_covered_calls(calls, price, dte)
        csp_matrix = cls._screen_cash_secured_puts(puts, price, dte)
        uoa_list = cls._detect_unusual_option_activity(calls, puts, price)

        is_high_vol = vol >= 35.0 or rsi <= 35.0 or analytics["iv_rv_spread"] > 3.0
        is_bullish = alignment_score >= 15.0
        is_bearish = alignment_score <= -20.0

        tactical_execution = cls._select_tactical_execution(
            price=price,
            dte=dte,
            expiration=options_data.get("selected_expiration", "Next Monthly"),
            cc_matrix=cc_matrix,
            csp_matrix=csp_matrix,
            is_bullish=is_bullish,
            is_bearish=is_bearish,
            is_high_vol=is_high_vol,
        )

        risk_warnings = [
            f"{h['indicator']} ({h['ratio']}) is {h['trend']}: {h['meaning']}."
            for h in hostile_forces[:2]
        ]
        if vol > 45.0:
            risk_warnings.append(
                f"Elevated 30-day volatility ({vol:.1f}%) indicates wide price swings; prefer conservative strike selection."
            )
        if analytics["iv_rv_spread"] < -5.0:
            risk_warnings.append(
                f"Implied Volatility ({analytics['iv_atm']:.1f}%) is discounted vs Realized Vol ({analytics['hv_30d']:.1f}%); option premiums are relatively lean."
            )
        if not risk_warnings:
            risk_warnings.append(
                "Macro indicators are balanced; monitor upcoming earnings release and FOMC rate decisions."
            )

        return {
            "strategy": tactical_execution["strategy"],
            "tactical_execution": tactical_execution,
            "options_analytics": analytics,
            "covered_call_matrix": cc_matrix,
            "cash_secured_put_matrix": csp_matrix,
            "unusual_activity": uoa_list,
            "options_chain": {
                "expiration": options_data.get("selected_expiration", ""),
                "dte": dte,
                "calls": cls._select_nearest_contracts(calls, price),
                "puts": cls._select_nearest_contracts(puts, price),
            },
            "risk_warnings": risk_warnings,
        }

    @classmethod
    def _analyze_options_chain(
        cls,
        ticker_info: Dict[str, Any],
        options_data: Dict[str, Any]
    ) -> Dict[str, Any]:
        """
        Calculates key options indicators: IV Rank, IV/RV spread, PCR (Vol & OI),
        Max Pain Theory Strike, and 30-day Expected Move cone.
        """
        price = _num(ticker_info.get("current_price"), 100.0)
        hv_30d = _num(ticker_info.get("historical_vol_30d"), 30.0)
        iv_atm = _num(options_data.get("implied_volatility_atm"), hv_30d)
        dte = int(_num(options_data.get("selected_dte"), 30))

        calls = options_data.get("calls") or []
        puts = options_data.get("puts") or []

        iv_rv_spread = round(iv_atm - hv_30d, 1)

        min_iv_est = max(10.0, hv_30d * 0.65)
        max_iv_est = max(50.0, hv_30d * 1.85)
        iv_rank = round(_clamp(((iv_atm - min_iv_est) / (max_iv_est - min_iv_est)) * 100.0, 0.0, 100.0), 1)
        iv_percentile = round(_clamp(iv_rank * 0.95 + 5.0, 0.0, 100.0), 1)

        total_call_vol = sum(int(_num(c.get("volume"), 0)) for c in calls)
        total_put_vol = sum(int(_num(p.get("volume"), 0)) for p in puts)
        pcr_vol = round(total_put_vol / total_call_vol, 2) if total_call_vol > 0 else 1.0

        total_call_oi = sum(int(_num(c.get("openInterest"), 0)) for c in calls)
        total_put_oi = sum(int(_num(p.get("openInterest"), 0)) for p in puts)
        pcr_oi = round(total_put_oi / total_call_oi, 2) if total_call_oi > 0 else 1.0

        max_pain = cls._calculate_max_pain(calls, puts, price)

        t_fraction = max(1, dte) / 365.0
        expected_move = round(max(0.0, price) * (iv_atm / 100.0) * math.sqrt(t_fraction), 2)
        expected_upper = round(price + expected_move, 2)
        expected_lower = round(price - expected_move, 2)
        expected_move_pct = round((expected_move / price) * 100.0, 1) if price > 0 else 0.0

        return {
            "iv_atm": round(iv_atm, 1),
            "hv_30d": round(hv_30d, 1),
            "iv_rv_spread": iv_rv_spread,
            "iv_rank": iv_rank,
            "iv_percentile": iv_percentile,
            "pcr_volume": pcr_vol,
            "pcr_open_interest": pcr_oi,
            "total_call_volume": total_call_vol,
            "total_put_volume": total_put_vol,
            "max_pain_strike": max_pain,
            "expected_move_30d": expected_move,
            "expected_move_pct": expected_move_pct,
            "expected_move_upper": expected_upper,
            "expected_move_lower": expected_lower,
        }

    @staticmethod
    def _calculate_max_pain(calls: List[Dict[str, Any]], puts: List[Dict[str, Any]], spot: float) -> float:
        """
        Calculates the strike price minimizing aggregate in-the-money option payout at expiration
        (Max Pain strike) in O(C + P + S log S) using prefix/suffix open-interest sums.
        """
        call_oi_by_strike: Dict[float, float] = {}
        put_oi_by_strike: Dict[float, float] = {}
        for c in calls:
            k = _num(c.get("strike"), 0.0)
            call_oi_by_strike[k] = call_oi_by_strike.get(k, 0.0) + _num(c.get("openInterest"), 0.0)
        for p in puts:
            k = _num(p.get("strike"), 0.0)
            put_oi_by_strike[k] = put_oi_by_strike.get(k, 0.0) + _num(p.get("openInterest"), 0.0)

        all_strikes = sorted(set(call_oi_by_strike) | set(put_oi_by_strike))
        if not all_strikes:
            return round(spot, 2)

        # Suffix sums give aggregate ITM put payout at each strike without subtraction cancellation.
        n = len(all_strikes)
        put_payout = [0.0] * n
        suffix_put_oi = 0.0
        suffix_put_strike_oi = 0.0
        for i in range(n - 1, -1, -1):
            s = all_strikes[i]
            put_payout[i] = suffix_put_strike_oi - s * suffix_put_oi
            oi = put_oi_by_strike.get(s, 0.0)
            suffix_put_oi += oi
            suffix_put_strike_oi += s * oi

        # Prefix sums give aggregate ITM call payout at each strike.
        min_payout = float("inf")
        max_pain_strike = spot
        prefix_call_oi = 0.0
        prefix_call_strike_oi = 0.0
        for i, s in enumerate(all_strikes):
            call_payout = s * prefix_call_oi - prefix_call_strike_oi
            total_payout = call_payout + put_payout[i]
            if total_payout < min_payout:
                min_payout = total_payout
                max_pain_strike = s
            oi = call_oi_by_strike.get(s, 0.0)
            prefix_call_oi += oi
            prefix_call_strike_oi += s * oi

        return round(float(max_pain_strike), 2)

    @staticmethod
    def _screen_covered_calls(calls: List[Dict[str, Any]], spot: float, dte: int) -> Dict[str, Any]:
        """
        Screens optimal OTM call strikes across Conservative (0.20Δ), Balanced (0.30Δ),
        and Aggressive (0.40Δ) tiers for Selling Covered Calls.
        """
        otm_calls = [c for c in calls if _num(c.get("strike"), 0.0) >= spot] or calls
        if not otm_calls:
            return {tier: {} for tier, _ in _DELTA_TIERS}

        annualizer = 365.0 / max(1, dte)
        matrix: Dict[str, Any] = {}
        for tier_key, target_delta in _DELTA_TIERS:
            best = min(otm_calls, key=lambda c: abs(_num(c.get("delta"), 0.5) - target_delta))
            strike = _num(best.get("strike"), spot * 1.05)
            mid = _num(best.get("mid"), _num(best.get("lastPrice"), spot * 0.02))
            if spot > 0:
                otm_pct = round(((strike - spot) / spot) * 100.0, 1)
                # Annualized Yield if Unassigned: (Premium / Spot) * (365 / DTE) * 100
                yield_unassigned = round((mid / spot) * annualizer * 100.0, 1)
                # Total Return if Called Away: ((Strike - Spot + Premium) / Spot) * 100
                return_called = round(((strike - spot + mid) / spot) * 100.0, 1)
                # Downside Cushion Buffer: (Premium / Spot) * 100
                downside_buf = round((mid / spot) * 100.0, 1)
            else:
                otm_pct = 0.0
                yield_unassigned = 0.0
                return_called = 0.0
                downside_buf = 0.0

            matrix[tier_key] = {
                "tier_name": f"{int(target_delta * 100)}Δ Tier",
                "strike": strike,
                "delta": _num(best.get("delta"), target_delta),
                "theta": _num(best.get("theta"), -0.05),
                "bid": _num(best.get("bid"), mid * 0.95),
                "ask": _num(best.get("ask"), mid * 1.05),
                "mid": mid,
                "otm_pct": otm_pct,
                "yield_unassigned": yield_unassigned,
                "return_called_away": return_called,
                "downside_protection": downside_buf,
                "dte": dte,
            }
        return matrix

    @staticmethod
    def _screen_cash_secured_puts(puts: List[Dict[str, Any]], spot: float, dte: int) -> Dict[str, Any]:
        """
        Screens optimal OTM put strikes across Conservative (0.20Δ), Balanced (0.30Δ),
        and Aggressive (0.40Δ) tiers for Selling Cash-Secured Puts.
        """
        otm_puts = [p for p in puts if _num(p.get("strike"), 0.0) <= spot] or puts
        if not otm_puts:
            return {tier: {} for tier, _ in _DELTA_TIERS}

        annualizer = 365.0 / max(1, dte)
        matrix: Dict[str, Any] = {}
        for tier_key, target_delta in _DELTA_TIERS:
            # Put deltas are negative (-0.20, -0.30, -0.40).
            best = min(otm_puts, key=lambda p: abs(abs(_num(p.get("delta"), -0.5)) - target_delta))
            strike = _num(best.get("strike"), spot * 0.95)
            mid = _num(best.get("mid"), _num(best.get("lastPrice"), spot * 0.02))
            otm_pct = round(((spot - strike) / spot) * 100.0, 1) if spot > 0 else 0.0

            # Collateral required per contract = Strike * 100
            collateral = round(strike * 100.0, 2)
            # Net Effective Cost Basis if assigned = Strike - Premium
            net_cost = round(strike - mid, 2)
            discount_pct = round(((spot - net_cost) / spot) * 100.0, 1) if spot > 0 else 0.0
            # Annualized Return on Collateral (ROC) = (Premium / Strike) * (365 / DTE) * 100
            annualized_roc = round((mid / strike) * annualizer * 100.0, 1) if strike > 0 else 0.0

            matrix[tier_key] = {
                "tier_name": f"{int(target_delta * 100)}Δ Tier",
                "strike": strike,
                "delta": _num(best.get("delta"), -target_delta),
                "theta": _num(best.get("theta"), -0.05),
                "bid": _num(best.get("bid"), mid * 0.95),
                "ask": _num(best.get("ask"), mid * 1.05),
                "mid": mid,
                "otm_pct": otm_pct,
                "collateral_required": collateral,
                "net_cost_basis": net_cost,
                "discount_pct": discount_pct,
                "annualized_roc": annualized_roc,
                "dte": dte,
            }
        return matrix

    @staticmethod
    def _detect_unusual_option_activity(
        calls: List[Dict[str, Any]],
        puts: List[Dict[str, Any]],
        spot: float
    ) -> List[Dict[str, Any]]:
        """
        Detects unusual option flow anomalies and institutional positioning
        (Volume >= 30 and Vol/OI >= 1.4x or Dollar Flow >= $50k).
        """
        uoa_candidates: List[Dict[str, Any]] = []
        side_specs = (
            ("CALL", "Call", calls, "Bullish Call Buying / Sweep", "In-the-Money Call Accumulation"),
            ("PUT", "Put", puts, "Protective Put Buying / Hedge", "In-the-Money Put Sweep"),
        )

        for opt_type, label, contracts, otm_sentiment, itm_sentiment in side_specs:
            for contract in contracts:
                vol = int(_num(contract.get("volume"), 0))
                vol_oi = _num(contract.get("vol_oi_ratio"), 0.0)
                mid = _num(contract.get("mid"), _num(contract.get("lastPrice"), 0.0))
                dollar_flow = round(vol * mid * 100.0, 2)

                if vol < 30 or (vol_oi < 1.4 and dollar_flow < 50000.0):
                    continue

                strike = _num(contract.get("strike"), spot)
                is_otm = strike >= spot if opt_type == "CALL" else strike <= spot
                uoa_candidates.append({
                    "option_type": opt_type,
                    "strike": strike,
                    "contract": contract.get("contractSymbol") or f"{label} ${strike}",
                    "volume": vol,
                    "open_interest": int(_num(contract.get("openInterest"), 0)),
                    "vol_oi_ratio": vol_oi,
                    "mid_price": mid,
                    "dollar_flow": dollar_flow,
                    "sentiment": otm_sentiment if is_otm else itm_sentiment,
                    "in_the_money": bool(contract.get("inTheMoney", False)),
                })

        uoa_candidates.sort(key=lambda x: x["dollar_flow"], reverse=True)
        return uoa_candidates[:6]

    @staticmethod
    def _format_gauge(score: float) -> str:
        """
        Creates a clean visual gauge.
        """
        normalized = int(_clamp((score + 100.0) / 20.0, 0, 10))
        filled = "=" * normalized
        empty = "-" * (10 - normalized)

        if score >= 20:
            color_badge = "Bullish"
        elif score <= -20:
            color_badge = "Bearish"
        else:
            color_badge = "Neutral"

        return f"[{filled}{empty}] {score:+.1f}/100 ({color_badge})"

    @staticmethod
    def _compute_composite_score(
        ticker_info: Dict[str, Any],
        options_data: Dict[str, Any],
        alignment_score: float,
    ) -> float:
        tech_score = 10.0 if _num(ticker_info.get("diff_ma50_pct"), 0.0) > 0 else -10.0
        tech_score += 10.0 if _num(ticker_info.get("diff_ma200_pct"), 0.0) > 0 else -10.0

        gex_regime = str(options_data.get("gamma_regime") or "")
        if "POSITIVE GAMMA" in gex_regime:
            gamma_score = 15.0
        elif "NEGATIVE GAMMA" in gex_regime:
            gamma_score = -15.0
        else:
            gamma_score = 0.0

        return _clamp(alignment_score * 0.60 + tech_score + gamma_score, -100.0, 100.0)

    @staticmethod
    def _classify_traffic_light(composite_score: float, ticker: str) -> Tuple[str, str, str, str]:
        if composite_score >= 18.0:
            return (
                "GREEN LIGHT",
                "#059669",
                "Favorable Uptrend / Safe Accumulation",
                f"Market conditions are solidly in {ticker}'s favor with healthy business fundamentals and strong institutional price support.",
            )
        if composite_score <= -18.0:
            return (
                "RED LIGHT",
                "#E11D48",
                "Defensive / Downside Risk Caution",
                f"Warning lights are flashing across borrowing and macro markets; protect capital and avoid chasing {ticker}.",
            )
        return (
            "YELLOW LIGHT",
            "#D97706",
            "Neutral / Sideways Range-Bound",
            f"{ticker} is moving sideways in a neutral channel with balanced push-and-pull between buyers and sellers.",
        )

    @staticmethod
    def _build_health_pillars(
        indicators: Dict[str, Dict[str, Any]],
        options_data: Dict[str, Any],
        price: float,
    ) -> Dict[str, Dict[str, Any]]:
        real_eco_signals = (
            indicators.get("COPX_GLD", {}).get("trend_signal", "Neutral"),
            indicators.get("PKG_SPY", {}).get("trend_signal", "Neutral"),
            indicators.get("XLY_XLP", {}).get("trend_signal", "Neutral"),
        )
        real_eco_bull = sum(1 for sig in real_eco_signals if "Rising" in sig)
        if real_eco_bull >= 2:
            real_eco_status = "Healthy & Expanding"
            real_eco_text = "Physical goods, factories, and shipping freight demand expanding."
        elif real_eco_bull == 0:
            real_eco_status = "Slowing Down"
            real_eco_text = "Physical demand and shipping freight volumes cooling down."
        else:
            real_eco_status = "Steady / Stable"
            real_eco_text = "Everyday physical goods and freight shipping demand holding steady."

        hyg_lqd = indicators.get("HYG_LQD", {}).get("trend_signal", "Neutral")
        if "Rising" in hyg_lqd:
            borrowing_status = "Solid / Easy Borrowing"
            borrowing_text = "Credit spreads narrow; corporate borrowing and liquidity healthy."
        elif "Falling" in hyg_lqd:
            borrowing_status = "Tightening Stress"
            borrowing_text = "Widening credit spreads; corporate borrowing and debt costs increasing."
        else:
            borrowing_status = "Normal / Balanced"
            borrowing_text = "Credit markets balanced with stable corporate debt financing."

        vix9d_vix = indicators.get("VIX9D_VIX", {}).get("trend_signal", "Neutral")
        vix_spx = indicators.get("VIX_SPX", {}).get("trend_signal", "Neutral")
        lottery_ratio = _num(options_data.get("lottery_call_ratio"), 10.0)
        if "Rising" in vix9d_vix or "Rising" in vix_spx:
            mood_status = "Anxious / Guarded"
            mood_text = "Elevated put hedging; short-term downside anxiety elevated."
        elif lottery_ratio > 25.0:
            mood_status = "Over-Excited (FOMO)"
            mood_text = "High retail lottery call speculation; pullback risk elevated."
        else:
            mood_status = "Calm & Orderly"
            mood_text = "Market sentiment calm; volatility orderly without panic spikes."

        flip_strike = _num(options_data.get("gamma_flip_strike"), price * 0.95)
        if price >= flip_strike:
            smart_money_status = "Supportive Floor"
            smart_money_text = f"Positive dealer gamma cushion above ${flip_strike:.2f} floor."
        else:
            smart_money_status = "Below Safety Floor"
            smart_money_text = f"Below ${flip_strike:.2f} safety floor; accelerating negative gamma zone."

        return {
            "real_economy": {
                "title": "Real Economy (Goods & Shipping)",
                "status": real_eco_status,
                "explanation": real_eco_text,
            },
            "borrowing_health": {
                "title": "Borrowing Health (Corporate Debts)",
                "status": borrowing_status,
                "explanation": borrowing_text,
            },
            "crowd_mood": {
                "title": "Crowd Mood (Fear vs Greed)",
                "status": mood_status,
                "explanation": mood_text,
            },
            "smart_money": {
                "title": "Smart Money (Institutional Safety Floor)",
                "status": smart_money_status,
                "safety_floor": f"${flip_strike:.2f}",
                "explanation": smart_money_text,
            },
        }

    @staticmethod
    def _build_plain_dollar_action(
        *,
        ticker: str,
        price: float,
        composite_score: float,
        selected_dte: int,
        best_csp: Dict[str, Any],
        best_cc: Dict[str, Any],
    ) -> Dict[str, Any]:
        if composite_score >= 0:
            strike = _num(best_csp.get("strike"), round(price * 0.92, 2))
            premium = _num(best_csp.get("mid"), 0.0)
            buffer_pct = _num(best_csp.get("otm_pct"), 8.0)
            net_cost = _num(best_csp.get("net_cost_basis"), round(strike - premium, 2))
            cash_upfront = int(round(premium * 100))
            ann_roc = _num(best_csp.get("annualized_roc"), 18.0)
            return {
                "headline": f"Get Paid ${cash_upfront} Today to Buy {ticker} at an {buffer_pct:.1f}% Discount",
                "directive": f"Sell ${strike:.2f} Put ({selected_dte} DTE)",
                "cash_collected_dollars": cash_upfront,
                "rate_val": round(ann_roc, 1),
                "rate_label": "Annualized ROC",
                "buffer_val": round(buffer_pct, 1),
                "buffer_label": "Downside Buffer",
                "summary": f"Collect ${cash_upfront} upfront cash per contract with downside protection to ${net_cost:.2f}.",
                "steps": [
                    f"1. Sell one ${strike:.2f} Put contract (expiring in {selected_dte} days).",
                    f"2. Collect ${cash_upfront} upfront cash deposited immediately into your account.",
                    f"3. Unassigned Outcome: If {ticker} stays above ${strike:.2f}, pocket the entire ${cash_upfront} ({ann_roc:.1f}% annualized return).",
                    f"4. Assigned Outcome: If {ticker} drops below ${strike:.2f}, acquire shares at net basis of ${net_cost:.2f} ({buffer_pct:.1f}% discount).",
                ],
            }

        strike = _num(best_cc.get("strike"), round(price * 1.05, 2))
        premium = _num(best_cc.get("mid"), 0.0)
        upside_pct = _num(best_cc.get("otm_pct"), 5.0)
        cash_upfront = int(round(premium * 100))
        ann_yield = _num(best_cc.get("yield_unassigned"), 18.0)
        max_profit = int(round((strike - price + premium) * 100))
        return {
            "headline": f"Collect ${cash_upfront} Defense Cash on Your {ticker} Shares",
            "directive": f"Sell ${strike:.2f} Call ({selected_dte} DTE)",
            "cash_collected_dollars": cash_upfront,
            "rate_val": round(ann_yield, 1),
            "rate_label": "Annualized Yield",
            "buffer_val": round(upside_pct, 1),
            "buffer_label": "Price Upside Cap",
            "summary": f"Collect ${cash_upfront} upfront cash per 100 shares for downside defense while allowing {upside_pct:.1f}% upside.",
            "steps": [
                f"1. If holding 100 shares of {ticker}, sell one ${strike:.2f} Call contract ({selected_dte} DTE).",
                f"2. Collect ${cash_upfront} upfront cash credit as immediate downside defense.",
                f"3. Unassigned Outcome: If {ticker} stays below ${strike:.2f}, retain shares and keep ${cash_upfront} ({ann_yield:.1f}% annualized yield).",
                f"4. Called Away Outcome: If {ticker} rallies past ${strike:.2f}, deliver shares at ${strike:.2f} for total profit of ${max_profit}.",
            ],
        }

    @classmethod
    def _build_unified_synthesis(
        cls,
        ticker_info: Dict[str, Any],
        indicators: Dict[str, Dict[str, Any]],
        alignment_score: float,
        options_playbook: Dict[str, Any]
    ) -> Dict[str, Any]:
        """
        Creates a unified executive synthesis of stock movement:
        - Traffic Light Status (GREEN, YELLOW, RED)
        - 1-Sentence Headline Verdict
        - 4 Core Health Pillars (Real Economy, Credit Health, Market Sentiment, Institutional Floor)
        - Quantitative Action Plan (Directive, cash income, return rate, buffer)
        """
        ticker = ticker_info.get("ticker", "STOCK")
        price = ticker_info.get("current_price", 100.0)
        options_data = ticker_info.get("options_data", {})

        composite_score = cls._compute_composite_score(ticker_info, options_data, alignment_score)
        traffic_light, traffic_color, direction_title, verdict_headline = cls._classify_traffic_light(
            composite_score, ticker
        )
        pillars = cls._build_health_pillars(indicators, options_data, price)
        plain_dollar_action = cls._build_plain_dollar_action(
            ticker=ticker,
            price=price,
            composite_score=composite_score,
            selected_dte=options_data.get("selected_dte", 30),
            best_csp=options_playbook.get("cash_secured_put_matrix", {}).get("balanced", {}),
            best_cc=options_playbook.get("covered_call_matrix", {}).get("balanced", {}),
        )

        return {
            "traffic_light": traffic_light,
            "traffic_color": traffic_color,
            "composite_score": round(composite_score, 1),
            "direction_title": direction_title,
            "verdict_headline": verdict_headline,
            "pillars": pillars,
            "plain_dollar_action": plain_dollar_action,
        }
