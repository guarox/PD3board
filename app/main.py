import asyncio
from contextlib import asynccontextmanager
import json
import logging
import os
import threading
import time
from typing import Set, Dict, Any, List
from urllib.parse import urlparse

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from app.config import Config
from app.engine.command_parser import CommandParser
from app.engine.orderbook import OrderBook
from app.engine.tick_buffer import TickBuffer, Tick, Candle
from app.feeds.coinbase import CoinbaseFeed
from app.feeds.equities import EquitiesFeed
from app.feeds.news import NewsFeed
from app.feeds.yield_curve import YieldCurveFeed
from app.feeds.eco import EcoFeed
from app.feeds.world_macro import WorldMacroFeed
from app.feeds.options import OptionsFeed
from app.feeds.market_heatmap import MarketHeatmapFeed
from app.feeds.insider_holdings import InsiderHoldingsFeed
from app.feeds.ai_research import AIResearchFeed
from app.feeds.polymarket import PolymarketFeed
from app.feeds.market_data_client import market_data_client
from app.models.contracts import normalize_contract_payload

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("pd3board")


@asynccontextmanager
async def lifespan(app: FastAPI):
    await startup_event()
    try:
        yield
    finally:
        await shutdown_event()


def _read_app_version() -> str:
    ver_file = os.path.join(os.path.dirname(os.path.dirname(__file__)), "VERSION")
    try:
        with open(ver_file, "r", encoding="utf-8") as f:
            return f.read().strip() or "1.2.1"
    except Exception:
        return "1.2.1"

APP_VERSION = _read_app_version()
app = FastAPI(title="PD3board Financial Workstation", version=APP_VERSION, lifespan=lifespan)

CORS_ALLOWED_ORIGINS: List[str] = [
    o.strip()
    for o in os.environ.get(
        "CORS_ALLOW_ORIGINS",
        "https://pd3board.gilbertopina.com,https://pd3board.home.gilbertopina.com,http://localhost:8000",
    ).split(",")
    if o.strip()
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ALLOWED_ORIGINS,
    allow_credentials=False,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
)


def _validate_symbol(symbol: str) -> str:
    sym = (symbol or "").strip().upper()
    if not CommandParser.is_valid_ticker(sym):
        raise HTTPException(status_code=400, detail="Invalid ticker symbol")
    return sym

@app.middleware("http")
async def static_cache_coherency_middleware(request: Request, call_next):
    response = await call_next(request)
    path = request.url.path
    if path == "/" or path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-cache, must-revalidate"
    return response

# Global Feeds
equities_feed = EquitiesFeed()
news_feed = NewsFeed()
yield_curve_feed = YieldCurveFeed()
eco_feed = EcoFeed()
world_macro_feed = WorldMacroFeed()
options_feed = OptionsFeed()
market_heatmap_feed = MarketHeatmapFeed()
insider_holdings_feed = InsiderHoldingsFeed()
ai_research_feed = AIResearchFeed()
polymarket_feed = PolymarketFeed()

MAX_TRACKED_SYMBOLS = 256
ORDERBOOK_SYNTH_TTL_SEC = 5.0
_state_lock = threading.RLock()
_background_tasks: List[asyncio.Task] = []
_orderbook_synth_ts: Dict[str, float] = {}
_tick_buffer_sync_ts: Dict[str, float] = {}

# Global In-Memory State
orderbooks: Dict[str, OrderBook] = {
    Config.DEFAULT_CRYPTO: OrderBook(Config.DEFAULT_CRYPTO, max_depth=Config.MAX_ORDERBOOK_DEPTH),
}
tick_buffers: Dict[str, TickBuffer] = {
    Config.DEFAULT_CRYPTO: TickBuffer(Config.DEFAULT_CRYPTO, max_ticks=Config.MAX_TICKS_BUFFER),
}
def _evict_if_needed(store: Dict[str, Any], max_size: int = MAX_TRACKED_SYMBOLS):
    with _state_lock:
        while len(store) >= max_size:
            oldest_key = next((k for k in store if k != Config.DEFAULT_CRYPTO), next(iter(store)))
            store.pop(oldest_key, None)

def sync_tick_buffer_with_real_candles(sym: str) -> TickBuffer:
    sym = sym.upper()
    with _state_lock:
        if sym in tick_buffers:
            tb = tick_buffers[sym]
        else:
            _evict_if_needed(tick_buffers, MAX_TRACKED_SYMBOLS)
            tb = TickBuffer(sym, max_ticks=Config.MAX_TICKS_BUFFER)
            tick_buffers[sym] = tb
    # Attempt to load real historical 1-minute intraday candles from upstream (e.g. Yahoo Finance)
    real_candles = equities_feed.get_historical_candles(sym)
    if real_candles:
        candle_objs = []
        for c in real_candles:
            b_time = (int(c["time"]) // 60) * 60
            c_open = float(c["open"])
            c_close = float(c["close"])
            c_high = max(float(c["high"]), c_open, c_close)
            c_low = min(float(c["low"]), c_open, c_close)
            c_vol = max(1.0, float(c.get("volume", 10.0)))

            candle_objs.append(
                Candle(
                    time=b_time,
                    open=c_open,
                    high=c_high,
                    low=c_low,
                    close=c_close,
                    volume=c_vol
                )
            )
        tb.upsert_candles(candle_objs, max_candles=3000)

    with _state_lock:
        _tick_buffer_sync_ts[sym] = time.time()
    return tb

def get_or_create_tick_buffer(sym: str) -> TickBuffer:
    sym = sym.upper()
    with _state_lock:
        tb = tick_buffers.get(sym)
    if tb is not None:
        with tb._lock:
            if len(tb.candles) >= 5:
                return tb

    tb = sync_tick_buffer_with_real_candles(sym)
    with tb._lock:
        if len(tb.candles) >= 5:
            return tb

    # Fallback to generating natural simulated historical candles around current security price
    expected_price = equities_feed.get_security_price(sym, prefer_live=True)
    base_price = expected_price if expected_price > 0 else 100.0
    now_ts = time.time()
    current_minute = int(now_ts // 60) * 60

    if base_price < 0.01:
        dec = 6
    elif base_price < 0.5:
        dec = 5
    elif base_price < 2.0:
        dec = 4
    elif base_price < 20.0:
        dec = 3
    else:
        dec = 2

    step = max(10 ** (-dec), base_price * (0.0004 if base_price > 10 else 0.0008))

    # Generate 500 realistic continuous minute candles ending near base_price
    import random
    rng = random.Random(hash(sym) & 0xFFFFFFFF)
    candles_list = []
    curr = base_price
    num_candles = 500
    for idx in range(num_candles):
        minute_ts = current_minute - (num_candles - 1 - idx) * 60
        drift = (rng.random() - 0.49) * step
        mean_reversion = (base_price - curr) * 0.04
        next_val = round(curr + drift + mean_reversion, dec)

        c_open = curr
        c_close = next_val
        body_min = min(c_open, c_close)
        body_max = max(c_open, c_close)
        wick_up = round(rng.uniform(0.1, 0.4) * step, dec)
        wick_dn = round(rng.uniform(0.1, 0.4) * step, dec)
        c_high = round(body_max + wick_up, dec)
        c_low = round(max(body_min - wick_dn, 0.000001), dec)
        c_vol = round(rng.uniform(200.0, 1500.0), 1)

        candles_list.append((minute_ts, c_open, c_high, c_low, c_close, c_vol))
        curr = next_val

    with tb._lock:
        for minute_ts, c_open, c_high, c_low, c_close, c_vol in candles_list:
            tb.candles[minute_ts] = Candle(
                time=minute_ts,
                open=c_open,
                high=c_high,
                low=c_low,
                close=c_close,
                volume=c_vol
            )
            tb.ticks.append(Tick(timestamp=minute_ts + 10, price=c_open, size=round(c_vol * 0.25, 1), side="buy"))
            tb.ticks.append(Tick(timestamp=minute_ts + 25, price=c_high, size=round(c_vol * 0.25, 1), side="buy"))
            tb.ticks.append(Tick(timestamp=minute_ts + 40, price=c_low, size=round(c_vol * 0.25, 1), side="sell"))
            tb.ticks.append(Tick(timestamp=minute_ts + 55, price=c_close, size=round(c_vol * 0.25, 1), side="buy" if c_close >= c_open else "sell"))

    return tb

def _get_orderbook_tick_and_decimals(price: float):
    if price >= 10000:
        return 0.50, 2
    elif price >= 1000:
        return 0.25, 2
    elif price >= 100:
        return 0.05, 2
    elif price >= 10:
        return 0.01, 2
    elif price >= 2:
        return 0.005, 3
    elif price >= 0.1:
        return 0.0001, 4
    return 0.00001, 6

def get_or_create_orderbook(sym: str) -> OrderBook:
    sym = sym.upper()
    with _state_lock:
        if sym not in orderbooks:
            _evict_if_needed(orderbooks, MAX_TRACKED_SYMBOLS)
            orderbooks[sym] = OrderBook(sym, max_depth=Config.MAX_ORDERBOOK_DEPTH)
        ob = orderbooks[sym]
        last_synth = _orderbook_synth_ts.get(sym, 0.0)

    with ob._lock:
        has_bids = bool(ob.bids)

    if sym == Config.DEFAULT_CRYPTO and has_bids:
        return ob

    now_ts = time.time()
    if not has_bids or (sym != Config.DEFAULT_CRYPTO and (now_ts - last_synth) >= ORDERBOOK_SYNTH_TTL_SEC):
        price = equities_feed.get_security_price(sym, prefer_live=True)
        tick, dec = _get_orderbook_tick_and_decimals(price)

        raw_bids = []
        raw_asks = []
        for i in range(1, 11):
            bid_p = round(price - i * tick, dec)
            ask_p = round(price + i * tick, dec)
            bid_sz = round(10.0 + (hash(f"{sym}_b_{i}") % 80) * 1.5, 2)
            ask_sz = round(10.0 + (hash(f"{sym}_a_{i}") % 80) * 1.5, 2)
            raw_bids.append([bid_p, bid_sz])
            raw_asks.append([ask_p, ask_sz])
        ob.update_levels(raw_bids, raw_asks, update_id=int(now_ts * 1000))
        with _state_lock:
            _orderbook_synth_ts[sym] = now_ts
    return ob

active_connections: Set[WebSocket] = set()

class CommandRequest(BaseModel):
    command: str

async def _safe_close_ws(ws: Any):
    if hasattr(ws, "close"):
        try:
            res = ws.close()
            if asyncio.iscoroutine(res):
                await asyncio.wait_for(res, timeout=1.0)
        except Exception:
            pass

async def broadcast(message: Dict[str, Any]):
    if not active_connections:
        return
    payload = json.dumps(message)
    clients = list(active_connections)
    results = await asyncio.gather(
        *(asyncio.wait_for(ws.send_text(payload), timeout=2.0) for ws in clients),
        return_exceptions=True,
    )
    dead_connections = {ws for ws, res in zip(clients, results) if isinstance(res, Exception)}
    if dead_connections:
        active_connections.difference_update(dead_connections)
        await asyncio.gather(*(_safe_close_ws(ws) for ws in dead_connections), return_exceptions=True)

async def on_binance_tick(symbol: str, price: float, size: float, side: str):
    with _state_lock:
        if symbol not in tick_buffers:
            _evict_if_needed(tick_buffers, MAX_TRACKED_SYMBOLS)
            tick_buffers[symbol] = TickBuffer(symbol, max_ticks=Config.MAX_TICKS_BUFFER)
        tb = tick_buffers[symbol]
    tick = tb.add_tick(price, size, side)
    await broadcast({
        "type": "tick",
        "symbol": symbol,
        "price": price,
        "size": size,
        "side": side,
        "timestamp": tick.timestamp
    })

async def on_binance_depth(symbol: str, bids: list, asks: list, update_id: int):
    with _state_lock:
        if symbol not in orderbooks:
            _evict_if_needed(orderbooks, MAX_TRACKED_SYMBOLS)
            orderbooks[symbol] = OrderBook(symbol, max_depth=Config.MAX_ORDERBOOK_DEPTH)
        ob = orderbooks[symbol]
    ob.update_levels(bids, asks, update_id)
    await broadcast({
        "type": "depth",
        "symbol": symbol,
        "data": ob.get_snapshot()
    })
coinbase_feed = CoinbaseFeed(
    symbol="BTC-USD",
    on_tick=on_binance_tick,
    on_depth=on_binance_depth
)

async def equities_broadcaster():
    """Background task to broadcast equities/indices updates periodically."""
    broadcast_count = 0
    while True:
        try:
            broadcast_count += 1
            if broadcast_count % 2 == 0:
                await broadcast({
                    "type": "market_status",
                    "data": equities_feed.get_market_sessions()
                })

            if broadcast_count % 30 == 0:
                await broadcast({
                    "type": "yield_curve",
                    "data": await yield_curve_feed.get_curve_async()
                })

            updates = await asyncio.to_thread(equities_feed.update_ticks)
            if updates:
                await broadcast({
                    "type": "equities_update",
                    "data": updates
                })
                # Update in-memory tick buffers, order books, and broadcast live ticks
                for item in updates:
                    sym = item["symbol"]
                    price = item["price"]
                    chg = item["change"]
                    with _state_lock:
                        tb = tick_buffers.get(sym)
                    if tb is not None and sym.upper() not in ("BTC", "ETH", "SOL", "BTCUSD", "BTCUSDT", "ETHUSD", "ETHUSDT", "SOLUSD", "SOLUSDT"):
                        tick = tb.add_tick(
                            price=price,
                            size=round(50.0 + (hash(f"{sym}_{price}") % 50), 1),
                            side="buy" if chg >= 0 else "sell"
                        )
                        await broadcast({
                            "type": "tick",
                            "symbol": sym,
                            "price": price,
                            "size": round(50.0 + (hash(f"{sym}_{price}") % 50), 1),
                            "side": "buy" if chg >= 0 else "sell",
                            "timestamp": tick.timestamp
                        })
                    with _state_lock:
                        ob = orderbooks.get(sym)
                    if ob is not None and sym != Config.DEFAULT_CRYPTO:
                        tick, dec = _get_orderbook_tick_and_decimals(price)
                        raw_bids = []
                        raw_asks = []
                        for i in range(1, 11):
                            b_sz = round(15.0 + (hash(f"{sym}_b_{i}_{price}") % 75), 2)
                            a_sz = round(15.0 + (hash(f"{sym}_a_{i}_{price}") % 75), 2)
                            raw_bids.append([round(price - i * tick, dec), b_sz])
                            raw_asks.append([round(price + i * tick, dec), a_sz])
                        ob.update_levels(raw_bids, raw_asks, update_id=int(time.time() * 1000))
                        await broadcast({
                            "type": "depth",
                            "symbol": sym,
                            "data": ob.get_snapshot()
                        })
        except asyncio.CancelledError:
            break
        except Exception as e:
            logger.error(f"Error in equities broadcaster: {e}")
        await asyncio.sleep(1.0)

async def news_broadcaster():
    """Background task to poll live financial RSS news feeds and broadcast breaking items."""
    try:
        new_items = await news_feed.refresh_news()
        if new_items and active_connections:
            await broadcast({
                "type": "news",
                "data": news_feed.get_latest_news()
            })
    except asyncio.CancelledError:
        return
    except Exception as e:
        logger.error(f"Initial live news fetch error: {e}")

    while True:
        try:
            await asyncio.sleep(45.0)  # Check for breaking news every 45 seconds
            new_items = await news_feed.refresh_news()
            if new_items and active_connections:
                await broadcast({
                    "type": "news",
                    "data": news_feed.get_latest_news()
                })
        except asyncio.CancelledError:
            break
        except Exception as e:
            logger.error(f"Error in news broadcaster loop: {e}")

async def startup_event():
    logger.info("Starting PD3board feeds...")

    # Start Coinbase live feed (Binance passive in US IP environment)
    await coinbase_feed.start()

    # Pre-populate equity and crypto tick buffers in the background so Uvicorn binds :8000 immediately
    async def bootstrap_crypto():
        try:
            def _warm_equities():
                for sym in list(equities_feed.equities.keys()) + list(equities_feed.indices.keys()):
                    get_or_create_tick_buffer(sym)
                    get_or_create_orderbook(sym)

            await asyncio.to_thread(_warm_equities)
            for prod in ["BTC-USD", "ETH-USD", "SOL-USD"]:
                candles = await coinbase_feed.fetch_historical_candles(prod, granularity=60)
                if candles:
                    sym_base = prod.split("-")[0]
                    for target_sym in [prod.replace("-", ""), f"{sym_base}USDT", sym_base]:
                        tb = await asyncio.to_thread(get_or_create_tick_buffer, target_sym)
                        candle_objs = [
                            Candle(
                                time=(int(c["time"]) // 60) * 60,
                                open=float(c["open"]),
                                high=float(c["high"]),
                                low=float(c["low"]),
                                close=float(c["close"]),
                                volume=float(c["volume"])
                            )
                            for c in candles
                        ]
                        tb.upsert_candles(candle_objs)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.error(f"Error in bootstrap_crypto task: {e}")
    _background_tasks.clear()
    _background_tasks.extend([
        asyncio.create_task(bootstrap_crypto()),
        asyncio.create_task(equities_broadcaster()),
        asyncio.create_task(news_broadcaster()),
    ])

async def shutdown_event():
    logger.info("Stopping PD3board feeds...")
    for task in list(_background_tasks):
        if not task.done():
            task.cancel()
    if _background_tasks:
        await asyncio.gather(*_background_tasks, return_exceptions=True)
        _background_tasks.clear()
    await coinbase_feed.stop()
    await market_data_client.close()


# Static Files
static_dir = os.path.join(os.path.dirname(__file__), "static")
os.makedirs(static_dir, exist_ok=True)
app.mount("/static", StaticFiles(directory=static_dir), name="static")

@app.get("/")
async def get_index():
    index_file = os.path.join(static_dir, "index.html")
    if os.path.exists(index_file):
        return FileResponse(index_file, headers={"Cache-Control": "no-cache, must-revalidate"})
    return JSONResponse({"status": "PD3board API Running", "ui": "Compiling static bundle..."})

@app.get("/health")
async def health_check():
    return {
        "status": "healthy",
        "service": "PD3board",
        "connections": len(active_connections),
        "timestamp": time.time()
    }
@app.get("/VERSION", response_class=PlainTextResponse)
async def get_version():
    return APP_VERSION

@app.post("/api/command")
async def execute_command(req: CommandRequest):
    parsed = CommandParser.parse(req.command)
    if not parsed["valid"]:
        return JSONResponse({"success": False, "error": parsed["error"]}, status_code=400)

    fn = parsed["function"]
    ticker = parsed["ticker"] or Config.DEFAULT_EQUITY

    data: Dict[str, Any] = {}
    if fn in {"GP", "GIP"}:
        tb = await asyncio.to_thread(get_or_create_tick_buffer, ticker)
        data = {
            "symbol": ticker,
            "interval": "1M",
            "candles": tb.get_candles(limit=2500),
            "ticks": tb.get_recent_ticks()
        }
    elif fn == "L2":
        ob = await asyncio.to_thread(get_or_create_orderbook, ticker)
        data = ob.get_snapshot() if ob else {}
    elif fn == "WEI":
        data = {"indices": await equities_feed.get_wei_matrix_async()}
    elif fn == "TOP":
        data = {"news": await news_feed.get_latest_news_async()}
    elif fn == "YCRV":
        data = await yield_curve_feed.get_curve_async()
    elif fn == "DES":
        data = await equities_feed.get_security_description_async(ticker)
    elif fn == "ANR":
        data = await equities_feed.get_analyst_recommendations_async(ticker)
    elif fn == "FA":
        data = await equities_feed.get_financial_analysis_async(ticker)
    elif fn == "RV":
        data = await equities_feed.get_relative_valuation_async(ticker)
    elif fn == "EE":
        data = await equities_feed.get_earnings_estimates_async(ticker)
    elif fn == "WIRP":
        data = await world_macro_feed.get_wirp_async()
    elif fn == "WCRS":
        data = {"currencies": await world_macro_feed.get_wcrs_async()}
    elif fn == "FDM":
        data = {"commodities": await world_macro_feed.get_fdm_async()}
    elif fn == "ECO":
        data = {"events": await eco_feed.get_events_async()}
    elif fn == "OMON":
        data = await options_feed.get_options_chain_async(ticker)
    elif fn in {"MAPS", "HEAT"}:
        data = await market_heatmap_feed.get_market_heatmap_async()
    elif fn == "INSD":
        data = await insider_holdings_feed.get_insider_transactions_async(ticker)
    elif fn == "HDS":
        data = await insider_holdings_feed.get_institutional_holders_async(ticker)
    elif fn in {"AI", "RES"}:
        data = await ai_research_feed.generate_research_memo_async(ticker)
    elif fn in {"LANG", "TRACE"}:
        data = ai_research_feed.get_langfuse_telemetry()
    elif fn in {"POLY", "PRED", "PM"}:
        query_filter = parsed["ticker"]
        data = await polymarket_feed.get_markets_async(query=query_filter)
    elif fn == "HELP":
        data = {
            "help": [
                {"mnemonic": "GP", "desc": "Price Graph (Interactive candlestick & tick chart with 60 FPS Canvas)"},
                {"mnemonic": "L2", "desc": "Level 2 Order Book Depth Ladder with Spread in BPS"},
                {"mnemonic": "WEI", "desc": "World Equity Indices & Macro Rates (SPX, NDX, DJI, etc.)"},
                {"mnemonic": "DES", "desc": "Security Description, Fundamentals & Capital Structure"},
                {"mnemonic": "ANR", "desc": "Analyst Recommendations, Price Targets & Wall St Consensus"},
                {"mnemonic": "FA", "desc": "Financial Analysis 5-Year Statements (Income, Balance, Cash Flow)"},
                {"mnemonic": "RV", "desc": "Relative Valuation Peer Comparison Matrix (Multiples & Ratios)"},
                {"mnemonic": "EE", "desc": "Earnings & Estimates (Quarterly Surprises & Forward Guidance)"},
                {"mnemonic": "OMON", "desc": "Options Chain & Greeks Engine (Delta, Gamma, Theta, Vega, Max Pain)"},
                {"mnemonic": "MAPS", "desc": "S&P 500 Market Treemap / Heatmap by GICS Sectors & Performance"},
                {"mnemonic": "INSD", "desc": "SEC Form 4 Insider Trading Ledger (C-Suite & Director Trades)"},
                {"mnemonic": "HDS", "desc": "13F Institutional Major Holders & Float Ownership Breakdown"},
                {"mnemonic": "AI", "desc": "Autonomous AI Equity Research Analyst Investment Memo"},
                {"mnemonic": "LANG", "desc": "Langfuse LLM Observability & Trace Telemetry Engine"},
                {"mnemonic": "WIRP", "desc": "World Interest Rate Probabilities (FOMC Rate Hike/Cut Probabilities)"},
                {"mnemonic": "WCRS", "desc": "World Currency Ranker (Global FX Performance vs USD)"},
                {"mnemonic": "FDM", "desc": "Global Commodities & Energy Matrix (Oil, Gold, Copper, etc.)"},
                {"mnemonic": "TOP", "desc": "Top Financial Market News Wire with Ticker Tagging"},
                {"mnemonic": "YCRV", "desc": "US Treasury Benchmark Yield Curve (1M to 30Y)"},
                {"mnemonic": "ECO", "desc": "Economic Calendar & Global Macroeconomic Indicators"},
                {"mnemonic": "POLY", "desc": "Polymarket Prediction Markets & Binary Event Contracts (CLOB)"}
            ]
        }

    normalized_data = normalize_contract_payload(fn, data, ticker)

    return {
        "success": True,
        "parsed": parsed,
        "data": normalized_data
    }

@app.get("/api/wei")
async def get_wei():
    return await equities_feed.get_wei_matrix_async()

@app.get("/api/yield_curve")
async def get_yield_curve():
    return await yield_curve_feed.get_curve_async()

@app.get("/api/news")
async def get_news():
    return await news_feed.get_latest_news_async()

@app.get("/api/eco")
async def get_eco():
    return await eco_feed.get_events_async()

@app.get("/api/des/{symbol}")
async def get_des(symbol: str):
    sym = _validate_symbol(symbol)
    res = await equities_feed.get_security_description_async(sym)
    return normalize_contract_payload("DES", res, sym)

@app.get("/api/anr/{symbol}")
async def get_anr(symbol: str):
    sym = _validate_symbol(symbol)
    res = await equities_feed.get_analyst_recommendations_async(sym)
    return normalize_contract_payload("ANR", res, sym)

@app.get("/api/fa/{symbol}")
async def get_fa(symbol: str):
    sym = _validate_symbol(symbol)
    res = await equities_feed.get_financial_analysis_async(sym)
    return normalize_contract_payload("FA", res, sym)

@app.get("/api/rv/{symbol}")
async def get_rv(symbol: str):
    sym = _validate_symbol(symbol)
    res = await equities_feed.get_relative_valuation_async(sym)
    return normalize_contract_payload("RV", res, sym)

@app.get("/api/ee/{symbol}")
async def get_ee(symbol: str):
    sym = _validate_symbol(symbol)
    res = await equities_feed.get_earnings_estimates_async(sym)
    return normalize_contract_payload("EE", res, sym)

@app.get("/api/wirp")
async def get_wirp():
    res = await world_macro_feed.get_wirp_async()
    return normalize_contract_payload("WIRP", res)

@app.get("/api/wcrs")
async def get_wcrs():
    res = await world_macro_feed.get_wcrs_async()
    normalized = normalize_contract_payload("WCRS", res)
    return normalized.get("currencies", [])

@app.get("/api/fdm")
async def get_fdm():
    res = await world_macro_feed.get_fdm_async()
    normalized = normalize_contract_payload("FDM", res)
    return normalized.get("commodities", [])

@app.get("/api/options/{symbol}")
async def get_options(symbol: str):
    sym = _validate_symbol(symbol)
    res = await options_feed.get_options_chain_async(sym)
    return normalize_contract_payload("OMON", res, sym)

@app.get("/api/heatmap")
async def get_heatmap():
    res = await market_heatmap_feed.get_market_heatmap_async()
    return normalize_contract_payload("MAPS", res)

@app.get("/api/insiders/{symbol}")
async def get_insiders(symbol: str):
    sym = _validate_symbol(symbol)
    res = await insider_holdings_feed.get_insider_transactions_async(sym)
    return normalize_contract_payload("INSD", res, sym)

@app.get("/api/holders/{symbol}")
async def get_holders(symbol: str):
    sym = _validate_symbol(symbol)
    res = await insider_holdings_feed.get_institutional_holders_async(sym)
    return normalize_contract_payload("HDS", res, sym)

@app.get("/api/research/{symbol}")
async def get_research(symbol: str):
    sym = _validate_symbol(symbol)
    res = await ai_research_feed.generate_research_memo_async(sym)
    return normalize_contract_payload("AI", res, sym)
@app.get("/api/langfuse/stats")
async def get_langfuse_stats():
    return ai_research_feed.get_langfuse_telemetry()

@app.get("/api/polymarket")
async def get_polymarket(q: str = ""):
    res = await polymarket_feed.get_markets_async(query=q or None)
    return normalize_contract_payload("POLY", res)

@app.get("/api/help")
async def get_help():
    return {
        "functions": [
            {"mnemonic": "GP", "desc": "Price Graph (Interactive candlestick & tick chart with 60 FPS Canvas)"},
            {"mnemonic": "L2", "desc": "Level 2 Order Book Depth Ladder with Spread in BPS"},
            {"mnemonic": "WEI", "desc": "World Equity Indices & Macro Rates (SPX, NDX, DJI, etc.)"},
            {"mnemonic": "DES", "desc": "Security Description, Fundamentals & Capital Structure"},
            {"mnemonic": "ANR", "desc": "Analyst Recommendations, Price Targets & Wall St Consensus"},
            {"mnemonic": "FA", "desc": "Financial Analysis 5-Year Statements (Income, Balance, Cash Flow)"},
            {"mnemonic": "RV", "desc": "Relative Valuation Peer Comparison Matrix (Multiples & Ratios)"},
            {"mnemonic": "EE", "desc": "Earnings & Estimates (Quarterly Surprises & Forward Guidance)"},
            {"mnemonic": "OMON", "desc": "Options Chain & Greeks Engine (Delta, Gamma, Theta, Vega, Max Pain)"},
            {"mnemonic": "MAPS", "desc": "S&P 500 Market Treemap / Heatmap by GICS Sectors & Performance"},
            {"mnemonic": "INSD", "desc": "SEC Form 4 Insider Trading Ledger (C-Suite & Director Trades)"},
            {"mnemonic": "HDS", "desc": "13F Institutional Major Holders & Float Ownership Breakdown"},
            {"mnemonic": "AI", "desc": "Autonomous AI Equity Research Analyst Investment Memo"},
            {"mnemonic": "LANG", "desc": "Langfuse LLM Observability & Trace Telemetry Engine"},
            {"mnemonic": "WIRP", "desc": "World Interest Rate Probabilities (FOMC Rate Hike/Cut Probabilities)"},
            {"mnemonic": "WCRS", "desc": "World Currency Ranker (Global FX Performance vs USD)"},
            {"mnemonic": "FDM", "desc": "Global Commodities & Energy Matrix (Oil, Gold, Copper, etc.)"},
            {"mnemonic": "TOP", "desc": "Top Financial Market News Wire with Ticker Tagging"},
            {"mnemonic": "YCRV", "desc": "US Treasury Benchmark Yield Curve (1M to 30Y)"},
            {"mnemonic": "ECO", "desc": "Economic Calendar & Global Macroeconomic Indicators"},
            {"mnemonic": "POLY", "desc": "Polymarket Prediction Markets & Binary Event Contracts (CLOB)"}
        ],
        "sectors": ["EQUITY", "CRNCY", "INDEX", "GOVT", "CMDTY"],
        "shortcuts": [
            {"key": "/", "action": "Focus Bloomberg command line"},
            {"key": "Up / Down", "action": "Recall previous/next executed commands"},
            {"key": "Esc", "action": "Clear command input buffer or close modal"},
            {"key": "<GO>", "action": "Execute entered command"},
            {"key": "<CNCL>", "action": "Cancel current command input or dismiss modal"}
        ]
    }

@app.get("/api/orderbook/{symbol}")
async def get_orderbook(symbol: str):
    sym = _validate_symbol(symbol)
    ob = await asyncio.to_thread(get_or_create_orderbook, sym)
    return ob.get_snapshot() if ob else {}

@app.get("/api/market-status")
async def get_market_status():
    term_id = os.getenv("TERMINAL_ID") or os.getenv("HOSTNAME") or "PD3-WORKSTATION-01"
    return {
        "status": "success",
        "data": equities_feed.get_market_sessions(),
        "terminal_id": term_id.upper()
    }

@app.get("/api/ticks/{symbol}")
async def get_ticks(symbol: str, interval: str = "1M"):
    sym = _validate_symbol(symbol)
    norm_interval = interval.upper() if interval else "1M"
    if norm_interval not in {"1M", "5M", "15M", "1H", "1D"}:
        norm_interval = "1M"

    with _state_lock:
        prev_sync = _tick_buffer_sync_ts.get(sym, 0.0)
    tb = await asyncio.to_thread(get_or_create_tick_buffer, sym)
    with _state_lock:
        after_sync = _tick_buffer_sync_ts.get(sym, 0.0)

    if norm_interval == "1M":
        if (
            after_sync == prev_sync
            and (time.time() - after_sync) >= 5.0
            and sym not in ("BTC", "ETH", "SOL", "BTCUSD", "BTCUSDT", "ETHUSD", "ETHUSDT", "SOLUSD", "SOLUSDT")
        ):
            await asyncio.to_thread(sync_tick_buffer_with_real_candles, sym)
        return {
            "symbol": sym,
            "interval": "1M",
            "candles": tb.get_candles(limit=2500),
            "ticks": tb.get_recent_ticks()
        }

    # For multi-timeframe intervals (5M, 15M, 1H, 1D), fetch historical candles
    candles = await asyncio.to_thread(equities_feed.fetch_historical_candles, sym, norm_interval)
    return {
        "symbol": sym,
        "interval": norm_interval,
        "candles": candles,
        "ticks": tb.get_recent_ticks()
    }


def _is_ws_origin_allowed(websocket: WebSocket) -> bool:
    origin = (websocket.headers.get("origin") or "").strip()
    if not origin:
        return True
    if "*" in CORS_ALLOWED_ORIGINS or origin in CORS_ALLOWED_ORIGINS:
        return True
    host = (websocket.headers.get("host") or "").strip().lower()
    if host:
        parsed_origin = urlparse(origin)
        if parsed_origin.netloc.lower() == host:
            return True
    return False


@app.websocket("/ws/stream")
async def websocket_endpoint(websocket: WebSocket):
    await websocket.accept()

    if not _is_ws_origin_allowed(websocket):
        await websocket.close(code=1008)
        return

    if len(active_connections) >= Config.MAX_WS_CONNECTIONS:
        await websocket.close(code=1013)
        return

    active_connections.add(websocket)
    msg_window_start = time.monotonic()
    msg_count = 0
    MAX_MSGS_PER_WINDOW = 30
    WINDOW_SECONDS = 5.0

    try:
        term_id = os.getenv("TERMINAL_ID") or os.getenv("HOSTNAME") or "PD3-WORKSTATION-01"
        # Send initial snapshot upon connection
        await websocket.send_text(json.dumps({
            "type": "market_status",
            "data": equities_feed.get_market_sessions(),
            "terminal_id": term_id.upper()
        }))

        with _state_lock:
            ob = orderbooks.get(Config.DEFAULT_CRYPTO)
        if ob:
            await websocket.send_text(json.dumps({
                "type": "depth",
                "symbol": Config.DEFAULT_CRYPTO,
                "data": ob.get_snapshot()
            }))

        await websocket.send_text(json.dumps({
            "type": "wei",
            "data": await equities_feed.get_wei_matrix_async()
        }))

        await websocket.send_text(json.dumps({
            "type": "news",
            "data": await news_feed.get_latest_news_async()
        }))

        await websocket.send_text(json.dumps({
            "type": "yield_curve",
            "data": await yield_curve_feed.get_curve_async()
        }))

        while True:
            raw_text = await websocket.receive_text()
            if len(raw_text.encode("utf-8")) > Config.MAX_WS_MSG_BYTES:
                logger.warning("Closing WebSocket connection: message exceeded MAX_WS_MSG_BYTES")
                await websocket.close(code=1009)
                break

            now_mono = time.monotonic()
            if now_mono - msg_window_start > WINDOW_SECONDS:
                msg_window_start = now_mono
                msg_count = 0
            msg_count += 1
            if msg_count > MAX_MSGS_PER_WINDOW:
                logger.warning("Closing WebSocket connection: message rate limit exceeded")
                await websocket.close(code=1008)
                break

            try:
                msg = json.loads(raw_text)
                if isinstance(msg, dict) and msg.get("action") == "command":
                    parsed = CommandParser.parse(str(msg.get("command", "")))
                    await websocket.send_text(json.dumps({
                        "type": "command_result",
                        "parsed": parsed
                    }))
            except Exception as e:
                logger.error(f"Error processing client message: {e}")

    except WebSocketDisconnect:
        pass
    except Exception as e:
        logger.error(f"WebSocket connection error: {e}")
    finally:
        active_connections.discard(websocket)
