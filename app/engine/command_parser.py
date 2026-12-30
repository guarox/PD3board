import re
from typing import Dict, Any, Optional

SECTORS = {"EQUITY", "CRNCY", "INDEX", "GOVT", "CMDTY"}
FUNCTIONS = {
    "GP", "GIP", "L2", "DES", "WEI", "TOP", "NEWS", "YCRV", "ECO", "HELP",
    "ANR", "FA", "RV", "EE", "WIRP", "WCRS", "FDM",
    "OMON", "MAPS", "HEAT", "AI", "RES", "INSD", "HDS",
    "LANG", "TRACE", "POLY", "PRED", "PM"
}

# Aliases
FUNCTION_ALIASES = {
    "NEWS": "TOP",
    "HEAT": "MAPS",
    "RES": "AI",
    "TRACE": "LANG",
    "PRED": "POLY",
    "PM": "POLY"
}
VALID_TICKER_RE = re.compile(r"^[A-Z0-9.^=_-]{1,16}$")
GOVT_TICKER_RE = re.compile(r"^US\d{1,2}[MY]$")
CRYPTO_EXACT_TICKERS = {"BTC", "ETH", "SOL", "DOGE", "BNB", "ADA", "XRP"}
CRYPTO_SUFFIXES = ("USDT", "USD", "=X")


def is_valid_ticker(symbol: str) -> bool:
    if not symbol or not isinstance(symbol, str):
        return False
    sym = symbol.strip().upper()
    if ".." in sym:
        return False
    return bool(VALID_TICKER_RE.match(sym))


def _infer_sector(ticker: str) -> str:
    if ticker in {"SPX", "NDX", "DJI", "VIX", "RUT"}:
        return "INDEX"
    if ticker in CRYPTO_EXACT_TICKERS or ticker.endswith(CRYPTO_SUFFIXES):
        return "CRNCY"
    if GOVT_TICKER_RE.match(ticker):
        return "GOVT"
    return "EQUITY"


class CommandParser:
    VALID_TICKER_RE = VALID_TICKER_RE
    is_valid_ticker = staticmethod(is_valid_ticker)
    """
    Parses Bloomberg-style terminal commands:
    Pattern: <TICKER> [SECTOR] [FUNCTION] <GO>
    Or standalone functions: <FUNCTION> <GO>
    Or prefix functions: <FUNCTION> <TICKER> <GO>
    """

    @staticmethod
    def parse(raw_command: str) -> Dict[str, Any]:
        if not raw_command:
            return {"valid": False, "error": "Empty command"}

        # Strip whitespace, uppercase, and remove optional trailing <GO> or GO
        clean = raw_command.strip().upper()
        clean = re.sub(r"<\s*GO\s*>$", "", clean).strip()
        clean = re.sub(r"\s+GO$", "", clean).strip()

        tokens = clean.split()
        if not tokens:
            return {"valid": False, "error": "No tokens found"}

        # Check for standalone functions (e.g. WEI, TOP, YCRV, ECO, HELP, MAPS, HEAT, WIRP, WCRS, FDM)
        if len(tokens) == 1 and tokens[0] in FUNCTIONS:
            fn = tokens[0]
            fn = FUNCTION_ALIASES.get(fn, fn)
            return {
                "valid": True,
                "ticker": None,
                "sector": None,
                "function": fn,
                "raw": raw_command
            }

        # Check for prefix function syntax (e.g. "FA AAPL", "DES ETHUSDT", "OMON NVDA", "DES AI", "FA PM")
        if len(tokens) >= 2 and tokens[0] in FUNCTIONS and tokens[1] not in SECTORS:
            fn = FUNCTION_ALIASES.get(tokens[0], tokens[0])
            ticker = tokens[1]
            if not is_valid_ticker(ticker):
                return {"valid": False, "error": f"Invalid ticker symbol: {ticker}"}
            sector = None
            if len(tokens) >= 3 and tokens[2] in SECTORS:
                sector = tokens[2]

            if not sector:
                sector = _infer_sector(ticker)

            return {
                "valid": True,
                "ticker": ticker,
                "sector": sector,
                "function": fn,
                "raw": raw_command
            }

        ticker = tokens[0]
        if not is_valid_ticker(ticker):
            return {"valid": False, "error": f"Invalid ticker symbol: {ticker}"}
        sector = None
        function = "GP"  # Default function is Price Graph

        # Inspect remaining tokens
        for token in tokens[1:]:
            if token in SECTORS:
                sector = token
            elif token in FUNCTIONS:
                function = FUNCTION_ALIASES.get(token, token)

        # Infer sector if omitted
        if not sector:
            sector = _infer_sector(ticker)
        return {
            "valid": True,
            "ticker": ticker,
            "sector": sector,
            "function": function,
            "raw": raw_command
        }
