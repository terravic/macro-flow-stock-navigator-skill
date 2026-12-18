"""
Main Execution Script for Macro Flow Stock Navigator.
Retrieves real-time market indicators, executes decision engine, and outputs
Markdown dashboard or structured JSON.
"""

import sys
import os
import re
import math
import argparse
import tempfile

_PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, _PROJECT_ROOT)

from src.data_fetcher import MarketDataFetcher
from src.indicators import MacroIndicatorCalculator
from src.decision_engine import AlignmentDecisionEngine
from src.renderer import DashboardRenderer
from src.config import DEFAULT_NOMINAL_GDP_TRILLIONS

_TICKER_RE = re.compile(r"[A-Z0-9^._=-]{1,16}")
_VALID_FORMATS = ("markdown", "json", "summary", "html", "canvas")


def _atomic_write_utf8(path: str, content: str) -> None:
    """Atomically writes UTF-8 text via a sibling temp file (Windows-safe: closed before replace)."""
    target_path = os.path.abspath(path)
    target_dir = os.path.dirname(target_path)
    os.makedirs(target_dir, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=target_dir, prefix=".mfsn_", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as tmp_file:
            tmp_file.write(content)
        os.replace(tmp_path, target_path)
    except BaseException:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


def _configure_utf8_stdio() -> None:
    """Reconfigures stdout/stderr to UTF-8 so Unicode symbols never crash on cp1252/cp437."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def run_navigator(
    ticker: str = "GOOG",
    lookback_days: int = 90,
    output_format: str = "markdown",
    output_file: str = None,
    nominal_gdp: float = DEFAULT_NOMINAL_GDP_TRILLIONS,
    shares_held: int = 0,
    cash_available: float = 0.0
) -> str:
    """
    Executes the macro alignment workflow and returns rendered output.
    """
    if not isinstance(ticker, str):
        raise ValueError(f"Invalid --ticker value: {ticker!r}")
    ticker = ticker.upper().strip()
    if not ticker or not _TICKER_RE.fullmatch(ticker):
        raise ValueError(f"Invalid --ticker value: {ticker!r}")
    if isinstance(lookback_days, bool) or not isinstance(lookback_days, int) or lookback_days <= 0:
        raise ValueError(f"--lookback must be a positive integer, got {lookback_days!r}")
    if output_format not in _VALID_FORMATS:
        raise ValueError(
            f"Invalid --format value: {output_format!r}. Expected one of: {', '.join(_VALID_FORMATS)}"
        )
    if (
        isinstance(nominal_gdp, bool)
        or not isinstance(nominal_gdp, (int, float))
        or not math.isfinite(nominal_gdp)
        or nominal_gdp <= 0
    ):
        raise ValueError(f"--gdp must be a finite positive number, got {nominal_gdp!r}")
    if isinstance(shares_held, bool) or not isinstance(shares_held, int) or shares_held < 0:
        raise ValueError(f"--shares must be an integer >= 0, got {shares_held!r}")
    if (
        isinstance(cash_available, bool)
        or not isinstance(cash_available, (int, float))
        or not math.isfinite(cash_available)
        or cash_available < 0
    ):
        raise ValueError(f"--cash must be a finite number >= 0, got {cash_available!r}")
    if output_file is not None and not str(output_file).strip():
        raise ValueError("--output path must not be empty")

    fetcher = MarketDataFetcher()
    prices_dict, ticker_info = fetcher.fetch_market_and_ticker_data(
        ticker=ticker,
        lookback_days=lookback_days,
    )
    indicators = MacroIndicatorCalculator.compute_all_indicators(
        price_data=prices_dict,
        nominal_gdp=nominal_gdp,
    )
    decision = AlignmentDecisionEngine.evaluate(
        ticker_info=ticker_info,
        indicators=indicators,
    )

    if output_format == "summary":
        rendered = (
            f"[{decision['signal_badge']}] {ticker} (${ticker_info['current_price']:.2f}) | "
            f"Archetype: {decision['archetype_name']} | "
            f"Alignment: {decision['alignment_score']:+.1f}/100 | "
            f"Playbook: {decision['options_playbook']['tactical_execution']['strategy']}"
        )
    else:
        render_fn = {
            "json": DashboardRenderer.render_json,
            "html": DashboardRenderer.render_html,
            "canvas": DashboardRenderer.render_html,
            "markdown": DashboardRenderer.render_markdown,
        }[output_format]
        rendered = render_fn(
            ticker_info=ticker_info,
            indicators=indicators,
            decision=decision,
            shares_held=shares_held,
            cash_available=cash_available,
        )

    if output_file is not None:
        _atomic_write_utf8(output_file, rendered)
        try:
            rel_output = os.path.relpath(output_file, _PROJECT_ROOT)
        except ValueError:
            rel_output = os.path.abspath(output_file)
        print(f"[OUTPUT] Output saved to: {rel_output}", file=sys.stderr)

    return rendered

def main():
    _configure_utf8_stdio()
    parser = argparse.ArgumentParser(
        description="Macro Flow Stock Navigator - Real-Time Stock & Macro Decision Engine"
    )
    parser.add_argument(
        "--ticker", "-t",
        type=str,
        default="GOOG",
        help="Stock ticker symbol to analyze (e.g. GOOG, SOFI, NVDA, AAPL)"
    )
    parser.add_argument(
        "--lookback", "-l",
        type=int,
        default=90,
        help="Lookback period in trading days (default: 90)"
    )
    parser.add_argument(
        "--format", "-f",
        choices=list(_VALID_FORMATS),
        default="markdown",
        help="Output format: 'markdown', 'json', 'summary', 'html', or 'canvas' (interactive Web UI dashboard)"
    )
    parser.add_argument(
        "--output", "-o",
        type=str,
        default=None,
        help="Optional file path to save output"
    )
    parser.add_argument(
        "--gdp",
        type=float,
        default=DEFAULT_NOMINAL_GDP_TRILLIONS,
        help="Nominal US GDP in Trillions for SPX/GDP Buffett Indicator (default: 29.5)"
    )
    parser.add_argument(
        "--shares", "-s",
        type=int,
        default=0,
        help="Number of shares held for personalized Covered Call recommendation (e.g. --shares 200)"
    )
    parser.add_argument(
        "--cash", "-c",
        type=float,
        default=0.0,
        help="Cash capital available for personalized Cash-Secured Put recommendation (e.g. --cash 15000)"
    )

    args = parser.parse_args()

    try:
        output = run_navigator(
            ticker=args.ticker,
            lookback_days=args.lookback,
            output_format=args.format,
            output_file=args.output,
            nominal_gdp=args.gdp,
            shares_held=args.shares,
            cash_available=args.cash
        )
    except ValueError as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        sys.exit(2)

    print(output)

if __name__ == "__main__":
    main()
