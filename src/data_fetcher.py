"""
Data fetcher for Macro Flow Stock Navigator.
Retrieves real-time and historical market data for macro ratio indicators
and target stock equities.
"""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import itertools
import math
from statistics import NormalDist
from typing import Dict, Any, List, Optional, Tuple
import urllib.parse

import numpy as np
import pandas as pd
import requests

from src.config import (
    INDICATOR_TICKERS,
    TICKER_ARCHETYPE_LOOKUP,
    STOCK_ARCHETYPES,
)

_STD_NORMAL = NormalDist()
_SYNTHETIC_BENCHMARK_DEFAULTS = {
    "RSP": 165.0, "GLD": 220.0, "QQQ": 450.0, "IWM": 205.0,
    "SPHB": 88.0, "SPLV": 66.0, "XLY": 185.0, "XLP": 78.0,
    "VIX": 15.0, "SPX": 5000.0, "COPX": 74.0, "HYG": 77.0,
    "LQD": 104.0, "TIP": 106.0, "IEF": 91.0, "XBI": 150.0,
    "XLV": 179.0, "PKG": 253.0, "VIX9D": 17.5,
}


def _resolve_yahoo_range(lookback_days: int) -> str:
    if lookback_days <= 252:
        return "1y"
    if lookback_days <= 504:
        return "2y"
    return "5y"


def _safe_float(value: Any, default: float = 0.0) -> float:
    if value is None or isinstance(value, bool):
        return default
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return default
    return parsed if math.isfinite(parsed) else default


def _safe_int(value: Any, default: int = 0) -> int:
    if value is None or isinstance(value, bool):
        return default
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return default
    return int(parsed) if math.isfinite(parsed) else default


def _normalize_series_index(series: pd.Series) -> pd.Series:
    """Normalizes DatetimeIndex to tz-naive UTC midnight so cross-source joins never fail."""
    if isinstance(series.index, pd.DatetimeIndex):
        idx = pd.to_datetime(series.index, utc=True).normalize().tz_localize(None)
        series = pd.Series(series.to_numpy(dtype=float), index=idx)
    return series.sort_index()


def _build_option_contract(
    *,
    strike: float,
    bid: float,
    ask: float,
    mid: float,
    last_price: float,
    volume: int,
    open_interest: int,
    implied_volatility_pct: float,
    in_the_money: bool,
    delta: float,
    theta: float,
    gamma: float,
    vol_oi_ratio: float,
    contract_symbol: str,
) -> Dict[str, Any]:
    return {
        "strike": strike,
        "bid": bid,
        "ask": ask,
        "mid": mid,
        "lastPrice": last_price,
        "volume": volume,
        "openInterest": open_interest,
        "impliedVolatility": implied_volatility_pct,
        "inTheMoney": in_the_money,
        "delta": delta,
        "theta": theta,
        "gamma": gamma,
        "vol_oi_ratio": vol_oi_ratio,
        "contractSymbol": contract_symbol,
    }


def _black_scholes_prices_and_greeks(
    spot: float,
    strike: float,
    t: float,
    sigma: float,
    r: float = 0.045,
) -> Tuple[float, float, float, float, float, float, float]:
    """
    Computes Black-Scholes call/put prices and Greeks in one pass:
    (call_price, put_price, delta_call, delta_put, theta_call, theta_put, gamma).
    """
    sqrt_t = math.sqrt(t)
    sigma_sqrt_t = sigma * sqrt_t
    d1 = (math.log(spot / strike) + (r + 0.5 * sigma * sigma) * t) / sigma_sqrt_t
    d2 = d1 - sigma_sqrt_t

    nd1 = _STD_NORMAL.cdf(d1)
    nd2 = _STD_NORMAL.cdf(d2)
    pdf_d1 = _STD_NORMAL.pdf(d1)
    disc_strike = strike * math.exp(-r * t)

    call_price = max(0.05, spot * nd1 - disc_strike * nd2)
    put_price = max(0.05, disc_strike * (1.0 - nd2) - spot * (1.0 - nd1))

    theta_common = -spot * pdf_d1 * sigma / (2.0 * sqrt_t)
    theta_call = (theta_common - r * disc_strike * nd2) / 365.0
    theta_put = (theta_common + r * disc_strike * (1.0 - nd2)) / 365.0
    gamma = pdf_d1 / (spot * sigma_sqrt_t)

    return (
        call_price,
        put_price,
        round(nd1, 2),
        round(nd1 - 1.0, 2),
        round(theta_call, 3),
        round(theta_put, 3),
        round(gamma, 5),
    )


class MarketDataFetcher:
    """
    Fetches real-time and historical market data for target equities
    and macroeconomic ratio benchmarks.
    """

    MACRO_SYMBOLS = dict(INDICATOR_TICKERS)

    def __init__(self, request_timeout: int = 12):
        self.timeout = request_timeout
        self.headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        }

    def fetch_series_from_api(self, symbol: str, range_str: str = "1y") -> Optional[pd.Series]:
        """
        Fetches historical daily close price series for a given ticker symbol.
        """
        encoded_symbol = urllib.parse.quote(symbol, safe="")
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{encoded_symbol}"
        try:
            response = requests.get(
                url,
                params={"range": range_str, "interval": "1d"},
                headers=self.headers,
                timeout=self.timeout,
            )
            try:
                if response.status_code != 200:
                    return None
                payload = response.json()
            finally:
                response.close()
            if not isinstance(payload, dict):
                return None
            chart = payload.get("chart")
            result = chart.get("result") if isinstance(chart, dict) else None
            if not result:
                return None

            timestamps = result[0].get("timestamp") or []
            indicators_obj = result[0].get("indicators") or {}
            quotes = indicators_obj.get("quote") or [{}]
            closes = quotes[0].get("close") or [] if quotes and isinstance(quotes[0], dict) else []
            if not timestamps or not closes:
                return None

            clean_pairs = []
            for ts, c in zip(timestamps, closes):
                if ts is None or c is None or isinstance(c, bool):
                    continue
                c_val = float(c)
                if math.isfinite(c_val) and c_val > 0:
                    clean_pairs.append((ts, c_val))
            if not clean_pairs:
                return None

            ts_clean, closes_clean = zip(*clean_pairs)
            utc_dates = pd.to_datetime(ts_clean, unit="s", utc=True).normalize().tz_localize(None)
            series = pd.Series(closes_clean, index=utc_dates).sort_index()
            if not series.index.is_unique:
                series = series[~series.index.duplicated(keep="last")]
            return series
        except Exception:
            return None

    @staticmethod
    def _fetch_series_from_yfinance(ticker: str, range_str: str) -> Optional[pd.Series]:
        try:
            import yfinance as yf
            df_ticker = yf.download(ticker, period=range_str, progress=False, auto_adjust=True)
            if df_ticker.empty or "Close" not in df_ticker:
                return None
            close_data = df_ticker["Close"]
            if isinstance(close_data, pd.DataFrame):
                close_data = close_data.iloc[:, 0]
            series = pd.to_numeric(close_data, errors="coerce").replace([np.inf, -np.inf], np.nan).dropna()
            series = series[series > 0]
            if series.empty:
                return None
            series = _normalize_series_index(series)
            if not series.index.is_unique:
                series = series[~series.index.duplicated(keep="last")]
            return series
        except Exception:
            return None

    @staticmethod
    def _fill_synthetic_benchmarks(
        prices_dict: Dict[str, pd.Series],
        already_synthetic: Optional[List[str]] = None,
    ) -> List[str]:
        synthetic_benchmarks: List[str] = list(already_synthetic or [])
        if "SPY" not in prices_dict or len(prices_dict["SPY"]) == 0:
            return synthetic_benchmarks
        spy = prices_dict["SPY"]
        spy_last = _safe_float(spy.iloc[-1], 0.0)
        if spy_last <= 0:
            return synthetic_benchmarks
        min_required = min(5, len(spy))
        for sym, base_val in _SYNTHETIC_BENCHMARK_DEFAULTS.items():
            if sym not in prices_dict or len(prices_dict[sym]) < min_required:
                prices_dict[sym] = (spy / spy_last) * base_val
                if sym not in synthetic_benchmarks:
                    synthetic_benchmarks.append(sym)
        return synthetic_benchmarks

    def fetch_market_and_ticker_data(
        self,
        ticker: str,
        lookback_days: int = 120
    ) -> Tuple[Dict[str, pd.Series], Dict[str, Any]]:
        """
        Fetches real price series for all macro indicators and the target stock ticker.
        Returns:
            - prices_dict: Dict[str, pd.Series]
            - ticker_info: Dict[str, Any]
        """
        if isinstance(lookback_days, bool) or not isinstance(lookback_days, int) or lookback_days <= 0:
            raise ValueError(f"lookback_days must be a positive integer, got {lookback_days!r}")

        ticker = ticker.upper().strip()
        range_str = _resolve_yahoo_range(lookback_days)
        prices_dict: Dict[str, pd.Series] = {}
        equity_source = "yahoo_v8"

        target_series = self.fetch_series_from_api(ticker, range_str=range_str)
        if target_series is None or len(target_series) < 5:
            yf_series = self._fetch_series_from_yfinance(ticker, range_str)
            if yf_series is not None:
                target_series = yf_series
                equity_source = "yfinance"

        if target_series is None or len(target_series) < 5:
            raise ValueError(f"Failed to fetch market data for ticker '{ticker}'. Please ensure the symbol is valid.")

        target_series = target_series.tail(lookback_days)
        prices_dict[ticker] = target_series

        # Fetch macro benchmark series concurrently, reusing target_series when symbols overlap.
        to_fetch = {
            name: symbol
            for name, symbol in self.MACRO_SYMBOLS.items()
            if symbol != ticker
        }
        fetched_macros: Dict[str, Optional[pd.Series]] = {}
        with ThreadPoolExecutor(max_workers=6) as pool:
            futures = {
                name: pool.submit(self.fetch_series_from_api, symbol, range_str)
                for name, symbol in to_fetch.items()
            }
            for name, future in futures.items():
                fetched_macros[name] = future.result()

        for name, symbol in self.MACRO_SYMBOLS.items():
            if symbol == ticker:
                prices_dict[name] = target_series
                continue
            series = fetched_macros.get(name)
            if series is not None and len(series) >= 5:
                prices_dict[name] = series.tail(lookback_days)

        already_synthetic: List[str] = []
        if "SPX" not in prices_dict and "SPY" in prices_dict:
            prices_dict["SPX"] = prices_dict["SPY"] * 10.0
            already_synthetic.append("SPX")

        synthetic_benchmarks = self._fill_synthetic_benchmarks(
            prices_dict, already_synthetic=already_synthetic
        )

        ticker_info = self._calculate_ticker_metrics(ticker, target_series, prices_dict.get("SPY"))
        options_source = ticker_info.get("options_data", {}).get("source", "unknown")
        ticker_info["data_provenance"] = {
            "equity_source": equity_source,
            "options_source": options_source,
            "synthetic_benchmarks": synthetic_benchmarks,
            "has_synthetic_data": bool(synthetic_benchmarks) or options_source != "live_yahoo",
        }
        return prices_dict, ticker_info

    @staticmethod
    def _calculate_beta(returns: pd.Series, spy_series: Optional[pd.Series]) -> float:
        if spy_series is None or len(spy_series) <= 10:
            return 1.0
        target_norm = _normalize_series_index(returns)
        spy_norm = _normalize_series_index(spy_series)
        spy_returns = spy_norm.pct_change().replace([np.inf, -np.inf], np.nan).dropna()
        aligned = pd.DataFrame({"target": target_norm, "spy": spy_returns}).dropna()
        if len(aligned) <= 10:
            return 1.0
        cov_mat = np.cov(aligned["target"], aligned["spy"], ddof=1)
        var_spy = float(cov_mat[1, 1])
        cov_val = float(cov_mat[0, 1])
        if not (math.isfinite(var_spy) and math.isfinite(cov_val)) or var_spy <= 0:
            return 1.0
        return cov_val / var_spy

    def _calculate_ticker_metrics(
        self,
        ticker: str,
        target_series: pd.Series,
        spy_series: Optional[pd.Series] = None
    ) -> Dict[str, Any]:
        """
        Computes real technical metrics: Current Price, 50-MA, 200-MA, RSI(14), Beta, and Volatility.
        """
        current_price = _safe_float(target_series.iloc[-1], 0.0)
        prev_price = _safe_float(target_series.iloc[-2], current_price) if len(target_series) > 1 else current_price
        change_pct = ((current_price - prev_price) / prev_price) * 100.0 if prev_price != 0 else 0.0

        n_bars = len(target_series)
        ma50_series = target_series.rolling(min(50, n_bars), min_periods=min(5, n_bars)).mean()
        ma50 = _safe_float(ma50_series.iloc[-1], current_price)
        ma200_series = target_series.rolling(min(200, n_bars), min_periods=min(20, n_bars)).mean()
        ma200 = _safe_float(ma200_series.iloc[-1], ma50) if n_bars >= 20 else ma50

        diff_ma50_pct = ((current_price - ma50) / ma50) * 100.0 if ma50 != 0 else 0.0
        diff_ma200_pct = ((current_price - ma200) / ma200) * 100.0 if ma200 != 0 else 0.0

        rsi_14 = self._calculate_rsi(target_series, period=14)

        returns = target_series.pct_change().replace([np.inf, -np.inf], np.nan).dropna()
        raw_vol = float(returns.tail(30).std() * math.sqrt(252) * 100.0) if len(returns) >= 5 else 30.0
        vol_30d = raw_vol if math.isfinite(raw_vol) else 30.0
        beta = self._calculate_beta(returns, spy_series)

        archetype_key = self._classify_archetype(ticker, beta, vol_30d)
        archetype_data = STOCK_ARCHETYPES.get(archetype_key, STOCK_ARCHETYPES["MEGA_CAP_TECH"])

        tail_len = min(60, n_bars)
        dates_tail = [
            d.strftime("%Y-%m-%d") if hasattr(d, "strftime") else str(d)[:10]
            for d in target_series.index[-tail_len:]
        ]
        closes_tail = [round(float(c), 2) for c in target_series.iloc[-tail_len:]]
        ma50_tail = [
            round(float(m), 2) if not pd.isna(m) else close
            for m, close in zip(ma50_series.iloc[-tail_len:], closes_tail)
        ]
        ma200_tail = [
            round(float(m), 2) if not pd.isna(m) else close
            for m, close in zip(ma200_series.iloc[-tail_len:], closes_tail)
        ]
        last_trade_date = dates_tail[-1]

        options_data = self.fetch_option_chain(ticker, current_price, vol_30d)
        practitioner = self._fetch_practitioner_metrics(ticker)

        return {
            "ticker": ticker,
            "current_price": round(current_price, 2),
            "change_pct": round(change_pct, 2),
            "last_trade_date": last_trade_date,
            "ma50": round(ma50, 2),
            "diff_ma50_pct": round(diff_ma50_pct, 2),
            "ma200": round(ma200, 2),
            "diff_ma200_pct": round(diff_ma200_pct, 2),
            "rsi_14": round(rsi_14, 1),
            "historical_vol_30d": round(vol_30d, 1),
            "beta": round(beta, 2),
            "archetype_key": archetype_key,
            "archetype_name": archetype_data["name"],
            "archetype_desc": archetype_data["description"],
            "short_float_pct": practitioner["short_float_pct"],
            "days_to_cover": practitioner["days_to_cover"],
            "dark_pool_ratio_pct": practitioner["dark_pool_ratio_pct"],
            "moc_imbalance": practitioner["moc_imbalance"],
            "price_history": {
                "dates": dates_tail,
                "prices": closes_tail,
                "ma50": ma50_tail,
                "ma200": ma200_tail,
            },
            "options_data": options_data,
        }

    def _fetch_yahoo_crumb(self, session: requests.Session) -> Optional[str]:
        session.headers.update(self.headers)
        seed_resp = session.get("https://fc.yahoo.com", timeout=self.timeout)
        seed_resp.close()
        crumb_resp = session.get("https://query2.finance.yahoo.com/v1/test/getcrumb", timeout=self.timeout)
        try:
            if crumb_resp.status_code != 200:
                return None
            return crumb_resp.text.strip()
        finally:
            crumb_resp.close()

    def _fetch_live_yahoo_option_chain(
        self,
        ticker: str,
        spot_price: float,
        historical_vol: float,
    ) -> Optional[Dict[str, Any]]:
        with requests.Session() as session:
            crumb = self._fetch_yahoo_crumb(session)
            if not crumb:
                return None

            encoded_ticker = urllib.parse.quote(ticker, safe="")
            opt_url = f"https://query2.finance.yahoo.com/v7/finance/options/{encoded_ticker}"
            opt_resp = session.get(opt_url, params={"crumb": crumb}, timeout=self.timeout)
            try:
                if opt_resp.status_code != 200:
                    return None
                opt_payload = opt_resp.json()
            finally:
                opt_resp.close()

            chain_obj = opt_payload.get("optionChain") if isinstance(opt_payload, dict) else None
            results = chain_obj.get("result") if isinstance(chain_obj, dict) else None
            if not results:
                return None

            chosen = results[0]
            target_exp_ts = self._select_target_expiration(chosen.get("expirationDates") or [])
            current_opts = chosen.get("options") or []
            current_exp_ts = current_opts[0].get("expirationDate") if current_opts and isinstance(current_opts[0], dict) else None

            if target_exp_ts is not None and target_exp_ts != current_exp_ts:
                target_resp = session.get(
                    opt_url,
                    params={"date": int(target_exp_ts), "crumb": crumb},
                    timeout=self.timeout,
                )
                try:
                    if target_resp.status_code == 200:
                        target_payload = target_resp.json()
                        target_chain = target_payload.get("optionChain") if isinstance(target_payload, dict) else None
                        target_results = target_chain.get("result") if isinstance(target_chain, dict) else None
                        if target_results:
                            chosen = target_results[0]
                finally:
                    target_resp.close()

            processed = self._process_yahoo_option_chain(chosen, spot_price, historical_vol)
            if processed and (processed.get("calls") or processed.get("puts")):
                return processed
            return None

    def fetch_option_chain(
        self,
        ticker: str,
        spot_price: float = 100.0,
        historical_vol: float = 30.0
    ) -> Dict[str, Any]:
        """
        Fetches free real-time option chain data from Yahoo Finance.
        Falls back to a high-fidelity Black-Scholes synthetic model if network is unavailable.
        """
        ticker = ticker.upper().strip()
        try:
            live_chain = self._fetch_live_yahoo_option_chain(ticker, spot_price, historical_vol)
            if live_chain is not None:
                return live_chain
        except Exception:
            pass

        return self._generate_synthetic_option_chain(ticker, spot_price, historical_vol)

    @staticmethod
    def _select_target_expiration(
        exp_timestamps: list,
        target_dte: int = 35,
        min_dte: int = 21,
        max_dte: int = 50,
    ) -> Optional[int]:
        """Selects the expiration timestamp closest to target_dte (preferring 21-50 DTE)."""
        if not exp_timestamps:
            return None
        valid_ts = [_safe_int(ts, -1) for ts in exp_timestamps]
        valid_ts = [ts for ts in valid_ts if ts > 0]
        if not valid_ts:
            return None
        now_ts = datetime.now(timezone.utc).timestamp()
        candidates = [(ts, (ts - now_ts) / 86400.0) for ts in valid_ts]
        in_window = [item for item in candidates if min_dte <= item[1] <= max_dte]
        pool = in_window if in_window else [item for item in candidates if item[1] > 0]
        if not pool:
            return valid_ts[0]
        return min(pool, key=lambda item: abs(item[1] - target_dte))[0]

    def _parse_yahoo_contracts(
        self,
        raw_contracts: List[Dict[str, Any]],
        option_type: str,
        spot_price: float,
        dte: int,
        historical_vol: float,
        iv_samples: List[float],
    ) -> List[Dict[str, Any]]:
        is_call = option_type == "CALL"
        fallback_iv = max(0.05, historical_vol / 100.0)
        parsed: List[Dict[str, Any]] = []

        for raw in raw_contracts:
            if not isinstance(raw, dict):
                continue
            strike = _safe_float(raw.get("strike"), 0.0)
            if strike <= 0:
                continue
            bid = max(0.0, _safe_float(raw.get("bid"), 0.0))
            ask = max(0.0, _safe_float(raw.get("ask"), 0.0))
            last = max(0.0, _safe_float(raw.get("lastPrice"), 0.0))
            mid = round((bid + ask) / 2.0, 2) if (bid > 0 and ask > 0) else last
            iv = _safe_float(raw.get("impliedVolatility"), 0.0)
            vol = max(0, _safe_int(raw.get("volume"), 0))
            oi = max(0, _safe_int(raw.get("openInterest"), 0))
            default_itm = strike < spot_price if is_call else strike > spot_price
            raw_itm = raw.get("inTheMoney")
            itm = default_itm if raw_itm is None else bool(raw_itm)

            if 0.05 < iv < 2.5:
                iv_samples.append(iv)
                eff_iv = iv
            else:
                eff_iv = fallback_iv

            delta_call, delta_put, theta_call, theta_put, gamma = self._calculate_greeks(
                spot_price, strike, dte, eff_iv
            )
            vol_oi = round(vol / oi, 2) if oi > 0 else float(vol)

            parsed.append(
                _build_option_contract(
                    strike=strike,
                    bid=bid,
                    ask=ask,
                    mid=mid,
                    last_price=last,
                    volume=vol,
                    open_interest=oi,
                    implied_volatility_pct=round(eff_iv * 100.0, 1),
                    in_the_money=itm,
                    delta=delta_call if is_call else delta_put,
                    theta=theta_call if is_call else theta_put,
                    gamma=gamma,
                    vol_oi_ratio=vol_oi,
                    contract_symbol=str(raw.get("contractSymbol") or ""),
                )
            )
        return parsed

    def _process_yahoo_option_chain(
        self,
        result: Dict[str, Any],
        spot_price: float,
        historical_vol: float
    ) -> Dict[str, Any]:
        """
        Parses live Yahoo Finance option chain JSON and computes Greeks & flow metrics.
        """
        exp_timestamps = [_safe_int(ts, -1) for ts in (result.get("expirationDates") or [])]
        exp_timestamps = [ts for ts in exp_timestamps if ts > 0]
        options_list = result.get("options") or []
        if not exp_timestamps or not options_list or not isinstance(options_list[0], dict):
            return {}

        exp_dates = [datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d") for ts in exp_timestamps]
        first_opt = options_list[0]
        exp_ts = _safe_int(first_opt.get("expirationDate"), exp_timestamps[0])
        if exp_ts <= 0:
            exp_ts = exp_timestamps[0]
        exp_dt = datetime.fromtimestamp(exp_ts, tz=timezone.utc)
        selected_exp_date = exp_dt.strftime("%Y-%m-%d")
        dte = max(1, (exp_dt - datetime.now(timezone.utc)).days)

        iv_samples: List[float] = []
        calls_clean = self._parse_yahoo_contracts(
            first_opt.get("calls") or [], "CALL", spot_price, dte, historical_vol, iv_samples
        )
        puts_clean = self._parse_yahoo_contracts(
            first_opt.get("puts") or [], "PUT", spot_price, dte, historical_vol, iv_samples
        )

        atm_iv = float(np.median(iv_samples) * 100.0) if iv_samples else historical_vol
        iv_rv_spread = round(atm_iv - historical_vol, 1)

        microstructure = self._calculate_microstructure_metrics(calls_clean, puts_clean, spot_price)
        chain_result = {
            "source": "live_yahoo",
            "expiration_dates": exp_dates[:8],
            "selected_expiration": selected_exp_date,
            "selected_dte": dte,
            "implied_volatility_atm": round(atm_iv, 1),
            "historical_volatility_30d": round(historical_vol, 1),
            "iv_rv_spread": iv_rv_spread,
            "calls": sorted(calls_clean, key=lambda x: x["strike"]),
            "puts": sorted(puts_clean, key=lambda x: x["strike"]),
        }
        chain_result.update(microstructure)
        return chain_result

    def _generate_synthetic_option_chain(
        self,
        ticker: str,
        spot: float,
        historical_vol: float
    ) -> Dict[str, Any]:
        """
        Generates realistic Black-Scholes option chain for testing or offline environments.
        """
        dte = 32
        now_utc = datetime.now(timezone.utc)
        exp_date = (now_utc + timedelta(days=dte)).strftime("%Y-%m-%d")
        exp_dates = [
            (now_utc + timedelta(days=d)).strftime("%Y-%m-%d")
            for d in (11, 18, 32, 46, 60, 95)
        ]
        exp_yymmdd = exp_date.replace("-", "")[2:]

        iv_dec = max(0.12, historical_vol / 100.0)
        atm_iv = round(max(12.0, historical_vol * 1.02), 1)

        spot = max(0.05, float(spot))
        if spot > 150:
            step = 5.0
        elif spot > 50:
            step = 2.5
        elif spot > 10:
            step = 1.0
        elif spot > 2:
            step = 0.5
        else:
            step = max(0.05, round(spot * 0.05, 2))
        base_strike = round(spot / step) * step
        strikes = [s for s in (round(base_strike + i * step, 2) for i in range(-12, 13)) if s > 0]
        if not strikes:
            strikes = [round(spot, 2)]

        t = dte / 365.0
        calls: List[Dict[str, Any]] = []
        puts: List[Dict[str, Any]] = []

        for k in strikes:
            # Skew: OTM puts slightly higher IV, OTM calls lower IV
            skew_factor = 1.0 + (spot - k) / spot * 0.15
            iv_k = max(0.10, iv_dec * skew_factor)

            call_price, put_price, delta_call, delta_put, theta_call, theta_put, gamma = (
                _black_scholes_prices_and_greeks(spot, k, t, iv_k)
            )

            distance = abs(spot - k) / spot
            base_vol = max(10, int(3500 * math.exp(-distance * 8)))
            base_oi = max(50, int(7500 * math.exp(-distance * 5)))
            vol_oi = round(base_vol / base_oi, 2)

            bid_call = max(0.01, round(call_price * 0.97, 2))
            ask_call = max(0.05, round(call_price * 1.03, 2))
            bid_put = max(0.01, round(put_price * 0.97, 2))
            ask_put = max(0.05, round(put_price * 1.03, 2))
            iv_pct = round(iv_k * 100.0, 1)
            strike_code = f"{int(k * 1000):08d}"

            calls.append(
                _build_option_contract(
                    strike=k,
                    bid=bid_call,
                    ask=ask_call,
                    mid=round((bid_call + ask_call) / 2.0, 2),
                    last_price=round(call_price, 2),
                    volume=base_vol,
                    open_interest=base_oi,
                    implied_volatility_pct=iv_pct,
                    in_the_money=k < spot,
                    delta=delta_call,
                    theta=theta_call,
                    gamma=gamma,
                    vol_oi_ratio=vol_oi,
                    contract_symbol=f"{ticker}{exp_yymmdd}C{strike_code}",
                )
            )
            puts.append(
                _build_option_contract(
                    strike=k,
                    bid=bid_put,
                    ask=ask_put,
                    mid=round((bid_put + ask_put) / 2.0, 2),
                    last_price=round(put_price, 2),
                    volume=base_vol,
                    open_interest=base_oi,
                    implied_volatility_pct=iv_pct,
                    in_the_money=k > spot,
                    delta=delta_put,
                    theta=theta_put,
                    gamma=gamma,
                    vol_oi_ratio=vol_oi,
                    contract_symbol=f"{ticker}{exp_yymmdd}P{strike_code}",
                )
            )

        microstructure = self._calculate_microstructure_metrics(calls, puts, spot)
        chain_result = {
            "source": "synthetic_model",
            "expiration_dates": exp_dates,
            "selected_expiration": exp_date,
            "selected_dte": dte,
            "implied_volatility_atm": atm_iv,
            "historical_volatility_30d": round(historical_vol, 1),
            "iv_rv_spread": round(atm_iv - historical_vol, 1),
            "calls": calls,
            "puts": puts,
        }
        chain_result.update(microstructure)
        return chain_result

    def _calculate_greeks(
        self,
        spot: float,
        strike: float,
        dte_days: int,
        iv: float,
        r: float = 0.045
    ) -> Tuple[float, float, float, float, float]:
        """
        Computes Black-Scholes Greeks: (delta_call, delta_put, theta_call, theta_put, gamma).
        """
        if spot <= 0 or strike <= 0:
            return 0.5, -0.5, 0.0, 0.0, 0.01

        t = max(1, dte_days) / 365.0
        sigma = max(0.05, iv)
        _, _, delta_call, delta_put, theta_call, theta_put, gamma = _black_scholes_prices_and_greeks(
            spot, strike, t, sigma, r
        )
        return delta_call, delta_put, theta_call, theta_put, gamma

    def _calculate_rsi(self, series: pd.Series, period: int = 14) -> float:
        """
        Computes Wilder's Relative Strength Index.
        """
        delta = series.diff().dropna()
        if len(delta) < period:
            return 50.0

        recent = delta.iloc[-period:]
        avg_gain = recent.clip(lower=0).mean()
        avg_loss = (-recent.clip(upper=0)).mean()

        if pd.isna(avg_gain) or pd.isna(avg_loss) or (avg_gain + avg_loss) == 0:
            return 50.0
        if avg_loss == 0:
            return 100.0

        rs = avg_gain / avg_loss
        return float(100.0 - (100.0 / (1.0 + rs)))

    def _classify_archetype(self, ticker: str, beta: float, vol_30d: float) -> str:
        """
        Maps ticker to archetype taxonomy using known lookup or dynamic heuristics.
        """
        if ticker in TICKER_ARCHETYPE_LOOKUP:
            return TICKER_ARCHETYPE_LOOKUP[ticker]

        if beta > 1.45 or vol_30d > 45.0:
            return "HIGH_BETA_GROWTH"
        if beta < 0.80 and vol_30d < 22.0:
            return "DEFENSIVE_VALUE"
        if beta > 1.15:
            return "MEGA_CAP_TECH"
        return "CYCLICAL_INDUSTRIAL"

    def _fetch_short_interest_stats(self, ticker: str) -> Tuple[Optional[float], Optional[float]]:
        with requests.Session() as session:
            crumb = self._fetch_yahoo_crumb(session)
            if not crumb:
                return None, None

            encoded_ticker = urllib.parse.quote(ticker, safe="")
            resp = session.get(
                f"https://query2.finance.yahoo.com/v10/finance/quoteSummary/{encoded_ticker}",
                params={"crumb": crumb, "modules": "defaultKeyStatistics"},
                timeout=self.timeout,
            )
            try:
                if resp.status_code != 200:
                    return None, None
                payload = resp.json()
            finally:
                resp.close()

            qs = payload.get("quoteSummary") if isinstance(payload, dict) else None
            results = qs.get("result") if isinstance(qs, dict) else None
            if not results or not isinstance(results[0], dict):
                return None, None

            stats = results[0].get("defaultKeyStatistics")
            if not isinstance(stats, dict):
                return None, None
            float_obj = stats.get("shortPercentOfFloat")
            ratio_obj = stats.get("shortRatio")
            raw_float = float_obj.get("raw") if isinstance(float_obj, dict) else None
            raw_ratio = ratio_obj.get("raw") if isinstance(ratio_obj, dict) else None
            parsed_float = _safe_float(raw_float, float("nan"))
            parsed_ratio = _safe_float(raw_ratio, float("nan"))
            short_float = round(parsed_float * 100.0, 2) if math.isfinite(parsed_float) else None
            days_to_cover = round(parsed_ratio, 2) if math.isfinite(parsed_ratio) else None
            return short_float, days_to_cover

    def _fetch_practitioner_metrics(self, ticker: str) -> Dict[str, Any]:
        """
        Fetches practitioner signals:
        - Short Interest (% of float)
        - Days to Cover (Short Ratio)
        - Dark Pool Volume Ratio (%)
        - Closing MOC Imbalance tilt
        """
        short_float = None
        days_to_cover = None
        try:
            short_float, days_to_cover = self._fetch_short_interest_stats(ticker)
        except Exception:
            pass

        # Do not fabricate off-exchange dark pool or closing auction imbalance without a live feed.
        return {
            "short_float_pct": short_float,
            "days_to_cover": days_to_cover,
            "dark_pool_ratio_pct": None,
            "moc_imbalance": "Unavailable (No Live Feed)",
        }

    @staticmethod
    def _compute_gex_metrics(calls: list, puts: list, spot_price: float) -> Dict[str, Any]:
        strikes = sorted({c["strike"] for c in calls} | {p["strike"] for p in puts})
        calls_by_strike = {c["strike"]: c for c in calls}
        puts_by_strike = {p["strike"]: p for p in puts}

        spot_sq = spot_price ** 2
        cum_gex = 0.0
        prev_cum = 0.0
        prev_strike = strikes[0]
        flip_strike = None
        total_call_gex = 0.0
        total_put_gex = 0.0

        for k in strikes:
            c = calls_by_strike.get(k, {})
            p = puts_by_strike.get(k, {})
            c_gex = _safe_float(c.get("openInterest"), 0.0) * _safe_float(c.get("gamma"), 0.0) * spot_sq
            p_gex = -_safe_float(p.get("openInterest"), 0.0) * _safe_float(p.get("gamma"), 0.0) * spot_sq

            total_call_gex += c_gex
            total_put_gex += p_gex
            cum_gex += c_gex + p_gex

            if prev_cum < 0 and cum_gex >= 0:
                flip_strike = prev_strike + (-prev_cum / (cum_gex - prev_cum)) * (k - prev_strike)
            prev_cum = cum_gex
            prev_strike = k

        net_gex = total_call_gex + total_put_gex
        if flip_strike is None:
            flip_strike = strikes[0] if cum_gex >= 0 else strikes[-1]

        # Clamp within +/-30% of spot so sparse deep-OTM wing strikes cannot distort the gamma floor.
        flip_strike = max(spot_price * 0.70, min(spot_price * 1.30, flip_strike))

        gex_regime = (
            "POSITIVE GAMMA (Dealers dampening volatility / market stabilizer)"
            if spot_price >= flip_strike
            else "NEGATIVE GAMMA (Dealers accelerating volatility / downside accelerator)"
        )
        gex_formatted = f"+${net_gex / 1e6:.1f}M" if net_gex >= 0 else f"-${abs(net_gex) / 1e6:.1f}M"
        return {
            "net_gex_dollars": round(net_gex, 0),
            "net_gex_formatted": gex_formatted,
            "gamma_flip_strike": round(flip_strike, 2),
            "gamma_regime": gex_regime,
        }

    @staticmethod
    def _compute_skew_25d(calls: list, puts: list) -> Tuple[float, str]:
        best_put = min(puts, key=lambda x: abs(x.get("delta", -0.5) - (-0.25))) if puts else None
        best_call = min(calls, key=lambda x: abs(x.get("delta", 0.5) - 0.25)) if calls else None
        skew_25d = (
            round(best_put.get("impliedVolatility", 30.0) - best_call.get("impliedVolatility", 28.0), 1)
            if best_put and best_call
            else 2.1
        )
        if skew_25d > 4.5:
            return skew_25d, "High Downside Fear (Heavy Put Hedging Demand)"
        if skew_25d < -1.0:
            return skew_25d, "Speculative Call Skew (FOMO Upside Premium)"
        return skew_25d, "Orderly Volatility Smile (Balanced Hedging)"

    @staticmethod
    def _compute_lottery_call_metrics(calls: list) -> Tuple[float, str]:
        total_call_vol = sum(c.get("volume", 0) for c in calls)
        lottery_vol = sum(c.get("volume", 0) for c in calls if 0.01 <= c.get("delta", 0.5) <= 0.15)
        lottery_ratio = round((lottery_vol / total_call_vol * 100.0), 1) if total_call_vol > 0 else 8.5
        if lottery_ratio > 25.0:
            return lottery_ratio, "Euphoric Retail Speculation (Extreme Lottery Activity)"
        if lottery_ratio > 15.0:
            return lottery_ratio, "Elevated Speculative Lottery Calls"
        return lottery_ratio, "Disciplined Institutional Flow Distribution"

    @staticmethod
    def _detect_whale_flows(calls: list, puts: list) -> List[Dict[str, Any]]:
        unusual_trades: List[Dict[str, Any]] = []
        contracts = itertools.chain(
            (("CALL", c) for c in calls),
            (("PUT", p) for p in puts),
        )
        for opt_type, contract in contracts:
            vol = contract.get("volume", 0)
            vol_oi = contract.get("vol_oi_ratio", 0.0)
            if vol >= 300 and vol_oi >= 1.4:
                unusual_trades.append({
                    "type": opt_type,
                    "strike": contract.get("strike"),
                    "volume": vol,
                    "open_interest": contract.get("openInterest", 1),
                    "vol_oi_ratio": vol_oi,
                    "iv": contract.get("impliedVolatility"),
                    "signal": "BULLISH SWEEP" if opt_type == "CALL" else "BEARISH HEDGE",
                })
        unusual_trades.sort(key=lambda x: x["volume"] * x["vol_oi_ratio"], reverse=True)
        return unusual_trades[:4]

    def _calculate_microstructure_metrics(
        self,
        calls: list,
        puts: list,
        spot_price: float
    ) -> Dict[str, Any]:
        """
        Computes options microstructure analytics:
        - Net Dealer Gamma Exposure (GEX in $)
        - Gamma Flip Strike ($)
        - 25-Delta Put-Call Skew
        - Retail Lottery 5-Delta Call Ratio
        - Unusual Whales / Institutional Sweeps
        """
        if not calls and not puts:
            return {
                "net_gex_dollars": 0.0,
                "net_gex_formatted": "$0M",
                "gamma_flip_strike": spot_price,
                "gamma_regime": "NEUTRAL",
                "skew_25d": 2.0,
                "skew_signal": "Balanced Skew",
                "lottery_call_ratio": 10.0,
                "lottery_call_signal": "Normal Flow",
                "unusual_whale_flows": [],
            }

        gex_metrics = self._compute_gex_metrics(calls, puts, spot_price)
        skew_25d, skew_signal = self._compute_skew_25d(calls, puts)
        lottery_ratio, lottery_signal = self._compute_lottery_call_metrics(calls)
        whale_flows = self._detect_whale_flows(calls, puts)

        return {
            **gex_metrics,
            "skew_25d": skew_25d,
            "skew_signal": skew_signal,
            "lottery_call_ratio": lottery_ratio,
            "lottery_call_signal": lottery_signal,
            "unusual_whale_flows": whale_flows,
        }
