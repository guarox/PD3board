import pytest
from app.feeds.equities import EquitiesFeed
from app.feeds.yield_curve import YieldCurveFeed
from app.feeds.news import NewsFeed
from app.feeds.eco import EcoFeed
from app.engine.tick_buffer import TickBuffer

def test_equities_feed():
    feed = EquitiesFeed()
    matrix = feed.get_wei_matrix()
    assert len(matrix) >= 5
    symbols = [item["symbol"] for item in matrix]
    assert "SPX" in symbols
    assert "NDX" in symbols

    desc_aapl = feed.get_security_description("AAPL")
    assert desc_aapl["symbol"] == "AAPL"
    assert "market_cap" in desc_aapl
    assert desc_aapl["pe"] == 33.8
    assert desc_aapl["ceo"] == "Tim Cook"

    desc_mcd = feed.get_security_description("MCD")
    assert desc_mcd["symbol"] == "MCD"
    assert desc_mcd["name"] == "MCDONALD'S CORP"
    assert desc_mcd["pe"] == 26.4
    assert desc_mcd["market_cap"] == "214.5B"
    assert desc_mcd["exchange"] == "NYSE"

    anr = feed.get_analyst_recommendations("MCD")
    assert anr["symbol"] == "MCD"
    assert anr["consensus"] == "MODERATE BUY"
    assert anr["total_analysts"] >= 20
    assert len(anr["brokers"]) >= 3

    fa = feed.get_financial_analysis("MCD")
    assert fa["symbol"] == "MCD"
    assert len(fa["years"]) == 5
    assert len(fa["income_statement"]) >= 5

    rv = feed.get_relative_valuation("MCD")
    assert rv["symbol"] == "MCD"
    assert len(rv["peers"]) >= 4

    rv_bmo = feed.get_relative_valuation("BMO")
    assert rv_bmo["symbol"] == "BMO"
    assert "Bank" in rv_bmo["industry"]
    bmo_peers = [p["symbol"] for p in rv_bmo["peers"]]
    assert "BMO" in bmo_peers
    assert "RY" in bmo_peers
    assert "AAPL" not in bmo_peers

    ee = feed.get_earnings_estimates("MCD")
    assert ee["symbol"] == "MCD"
    assert len(ee["quarterly_history"]) >= 4

def test_world_macro_feed():
    from app.feeds.world_macro import WorldMacroFeed
    feed = WorldMacroFeed()
    
    wirp = feed.get_wirp()
    assert "current_target_rate" in wirp
    assert len(wirp["meetings"]) >= 3

    wcrs = feed.get_wcrs()
    assert len(wcrs) >= 6
    assert any(c["code"] == "JPY" for c in wcrs)

    fdm = feed.get_fdm()
    assert len(fdm) >= 6
    assert any(c["symbol"] == "CL1" for c in fdm)

def test_yield_curve_feed():
    feed = YieldCurveFeed()
    curve = feed.get_curve()
    assert "spread_2_10_bps" in curve
    assert len(curve["tenors"]) >= 5

def test_news_feed():
    feed = NewsFeed()
    news = feed.get_latest_news()
    assert len(news) > 0
    assert "headline" in news[0]
    assert "ticker" in news[0]
    assert "sentiment" in news[0]

    # Test ticker extraction heuristics
    assert feed.extract_ticker("Bitcoin jumps past 76k") == "BTCUSD"
    assert feed.extract_ticker("Nvidia unveils new Blackwell chip") == "NVDA"
    assert feed.extract_ticker("Fed rate cuts expected in December") == "US10Y"
    assert feed.extract_ticker("Southwest (LUV) reports earnings") == "LUV"

    # Test sentiment heuristics
    assert feed.classify_sentiment("S&P 500 surges to record highs") == "BULLISH"
    assert feed.classify_sentiment("Tech stocks plunge amid market selloff") == "BEARISH"
    assert feed.classify_sentiment("Central bank announces meeting date") == "NEUTRAL"

def test_news_feed_refresh():
    import asyncio
    feed = NewsFeed()
    new_items = asyncio.run(feed.refresh_news())
    assert isinstance(new_items, list)
    latest = feed.get_latest_news(5)
    assert len(latest) > 0
    assert "epoch" in latest[0]

def test_eco_feed():
    feed = EcoFeed()
    events = feed.get_events()
    assert len(events) >= 5
    event = events[0]
    assert "indicator" in event
    assert "actual" in event
    assert "impact" in event

def test_tick_buffer_candles():
    tb = TickBuffer("BTCUSDT", max_ticks=10)
    tb.add_tick(price=100.0, size=1.0, timestamp=1000.0)
    tb.add_tick(price=105.0, size=2.0, timestamp=1010.0)
    tb.add_tick(price=98.0, size=0.5, timestamp=1020.0)
    tb.add_tick(price=102.0, size=1.0, timestamp=1030.0)

    candles = tb.get_candles()
    assert len(candles) == 2
    c1 = candles[0]
    assert c1["open"] == 100.0
    assert c1["high"] == 105.0
    assert c1["close"] == 105.0
    assert c1["volume"] == 3.0

    c2 = candles[1]
    assert c2["open"] == 98.0
    assert c2["high"] == 102.0
    assert c2["close"] == 102.0
    assert c2["volume"] == 1.5

def test_coinbase_feed_instantiation():
    from app.feeds.coinbase import CoinbaseFeed
    feed = CoinbaseFeed(symbol="BTC-USD")
    assert feed.unified_symbol == "BTCUSD"
    assert feed.running is False

def test_index_security_price_and_des():
    feed = EquitiesFeed()
    spx_price = feed.get_security_price("SPX")
    assert spx_price > 5000.0

    ndx_price = feed.get_security_price("NDX")
    assert ndx_price > 18000.0

    mcd_price = feed.get_security_price("MCD")
    assert 200.0 < mcd_price < 400.0

    spx_des = feed.get_security_description("SPX")
    assert spx_des["symbol"] == "SPX"
    assert spx_des["name"] == "S&P 500 INDEX"
    assert "benchmark" in spx_des["description"].lower() or "benchmark" in spx_des["name"].lower()
    assert spx_des["exchange"] == "CBOE / NYSE / NASDAQ"

def test_options_feed():
    from app.feeds.options import OptionsFeed
    feed = OptionsFeed()
    omon = feed.get_options_chain("SPX")
    assert omon["symbol"] == "SPX"
    assert omon["spot_price"] > 5000
    assert "chain" in omon
    assert len(omon["chain"]) >= 7
    assert omon["max_pain_strike"] > 0
    # verify Greeks are calculated and populated
    atm_row = [r for r in omon["chain"] if r["is_atm"]][0]
    assert 0.4 <= atm_row["call_delta"] <= 0.6
    assert -0.6 <= atm_row["put_delta"] <= -0.4
    assert atm_row["call_gamma"] > 0
    assert atm_row["call_vega"] > 0

def test_market_heatmap_feed():
    from app.feeds.market_heatmap import MarketHeatmapFeed
    feed = MarketHeatmapFeed()
    heatmap = feed.get_sp500_heatmap()
    assert heatmap["index"] == "S&P 500"
    assert heatmap["total_symbols"] >= 20
    assert len(heatmap["sectors"]) >= 6
    tech_sector = [s for s in heatmap["sectors"] if "tech" in s["sector"].lower()][0]
    assert len(tech_sector["constituents"]) >= 4
    symbols = [c["symbol"] for c in tech_sector["constituents"]]
    assert "AAPL" in symbols
    assert "NVDA" in symbols

def test_insider_holdings_feed():
    from app.feeds.insider_holdings import InsiderHoldingsFeed
    feed = InsiderHoldingsFeed()
    insd = feed.get_insider_transactions("AAPL")
    assert insd["symbol"] == "AAPL"
    assert len(insd["transactions"]) >= 3
    assert "sentiment" in insd

    hds = feed.get_institutional_holders("AAPL")
    assert hds["symbol"] == "AAPL"
    assert len(hds["holders"]) >= 5
    assert hds["holders"][0]["rank"] == 1
    assert "Vanguard" in hds["holders"][0]["name"] or "BlackRock" in hds["holders"][0]["name"]

def test_ai_research_feed():
    from app.feeds.ai_research import AIResearchFeed
    feed = AIResearchFeed()
    memo = feed.generate_research_memo("NVDA")
    assert memo["symbol"] == "NVDA"
    assert "rating" in memo
    assert memo["target_price"] > memo["spot_price"]
    assert len(memo["competitive_moat"]) >= 3
    assert len(memo["growth_catalysts"]) >= 3
    assert len(memo["downside_risks"]) >= 3
    assert "fwd_pe" in memo["valuation_assessment"]

def test_market_sessions_and_hours():
    from app.feeds.equities import EquitiesFeed
    feed = EquitiesFeed()
    sessions = feed.get_market_sessions()
    assert "NYSE" in sessions
    assert "LSE" in sessions
    assert "TSE" in sessions
    assert sessions["CRNCY"] == "OPEN"
    assert sessions["NYSE"] in ("OPEN", "CLOSED", "AFTER-HOURS", "PRE-MARKET")

    # Crypto is always open 24/7
    assert feed.is_symbol_market_open("BTC") is True
    assert feed.is_symbol_market_open("ETHUSDT") is True
    # Private equity unlisted is always closed
    assert feed.is_symbol_market_open("SPACEX") is False

def test_crypto_excluded_from_synthetic_ticks():
    from app.feeds.equities import EquitiesFeed
    feed = EquitiesFeed()
    updates = feed.update_ticks()
    symbols = [u["symbol"].upper() for u in updates]
    crypto_symbols = {"BTC", "ETH", "SOL", "BTCUSD", "BTCUSDT", "ETHUSD", "ETHUSDT", "SOLUSD", "SOLUSDT"}
    assert not any(s in crypto_symbols for s in symbols)

def test_tick_buffer_pruning():
    from app.engine.tick_buffer import TickBuffer
    tb = TickBuffer("TEST", max_ticks=2000)
    # Add ticks across 3100 minutes to trigger circular buffer pruning
    for m in range(3100):
        tb.add_tick(price=100.0 + (m % 50), size=1.0, timestamp=float(m * 60))
    candles = tb.get_candles(limit=3000)
    assert len(tb.candles) <= 3000
    assert len(tb.candles) >= 2500
    assert len(candles) <= 3000

def test_equities_brownian_tick_walk():
    from app.feeds.equities import EquitiesFeed
    feed = EquitiesFeed()
    feed.indices["SPX"]["price"] = 7636.00
    # Simulate ticks
    feed.is_symbol_market_open = lambda s: True
    updates = feed.update_ticks()
    assert isinstance(updates, list)
    if "SPX" in feed.simulated_prices:
        sim_price = feed.simulated_prices["SPX"]
        # Ensure simulated price is within 1% of baseline 7636.00
        assert abs(sim_price - 7636.00) / 7636.00 < 0.01

def test_indices_baseline_prices():
    from app.feeds.equities import EquitiesFeed
    feed = EquitiesFeed()
    assert feed.indices["SPX"]["price"] >= 7000.0
    assert feed.indices["NDX"]["price"] >= 20000.0
    assert feed.indices["DJI"]["price"] >= 45000.0
    assert feed.get_security_price("SPX") >= 7000.0

@pytest.mark.asyncio
async def test_yield_curve_async_and_nonblocking():
    import time
    feed = YieldCurveFeed()
    feed.last_fetch = 0.0  # Force expired cache
    start = time.time()
    # In an async context, get_curve() must return instantly without blocking event loop
    curve = feed.get_curve()
    elapsed = time.time() - start
    assert elapsed < 0.1  # Must return immediately
    assert "spread_2_10_bps" in curve
    assert len(curve["tenors"]) >= 5

    # Async version should also succeed cleanly
    async_curve = await feed.get_curve_async()
    assert "spread_2_10_bps" in async_curve
    assert len(async_curve["tenors"]) >= 5

@pytest.mark.asyncio
async def test_wei_matrix_async():
    from app.feeds.equities import EquitiesFeed
    feed = EquitiesFeed()
    matrix = await feed.get_wei_matrix_async()
    assert len(matrix) >= 5
    symbols = [item["symbol"] for item in matrix]
    assert "SPX" in symbols


@pytest.mark.asyncio
async def test_insider_holdings_issue_1_form4_classification_and_sentiment(monkeypatch):
    from app.feeds.insider_holdings import InsiderHoldingsFeed
    from app.feeds.market_data_client import market_data_client

    # 1. Verify all Form 4 transaction codes and phrase classifications
    assert InsiderHoldingsFeed._classify_form4_transaction("", "P") == ("Purchase (P)", True)
    assert InsiderHoldingsFeed._classify_form4_transaction("", "S") == ("Sale (S)", True)
    assert InsiderHoldingsFeed._classify_form4_transaction("", "A") == ("Award/Grant (A)", False)
    assert InsiderHoldingsFeed._classify_form4_transaction("", "M") == ("Option Exercise (M)", False)
    assert InsiderHoldingsFeed._classify_form4_transaction("", "X") == ("Derivative Exercise (X)", False)
    assert InsiderHoldingsFeed._classify_form4_transaction("", "O") == ("Derivative Exercise (O)", False)
    assert InsiderHoldingsFeed._classify_form4_transaction("", "C") == ("Conversion (C)", False)
    assert InsiderHoldingsFeed._classify_form4_transaction("", "F") == ("Tax Withholding (F)", False)
    assert InsiderHoldingsFeed._classify_form4_transaction("", "G") == ("Gift (G)", False)
    assert InsiderHoldingsFeed._classify_form4_transaction("", "D") == ("Issuer Disposition (D)", False)
    assert InsiderHoldingsFeed._classify_form4_transaction("", "") == ("Unknown", False)
    assert InsiderHoldingsFeed._classify_form4_transaction("Unrecognized filing text", "Z") == ("Unknown", False)
    assert InsiderHoldingsFeed._classify_form4_transaction("Sale of shares in private deal", "J") == ("Unknown", False)
    assert InsiderHoldingsFeed._classify_form4_transaction("Purchase inside 401k plan", "I") == ("Unknown", False)

    # Verify non-open-market text overrides generic sale/purchase keywords
    assert InsiderHoldingsFeed._classify_form4_transaction("Sale to cover tax withholding obligation") == ("Tax Withholding (F)", False)
    assert InsiderHoldingsFeed._classify_form4_transaction("Stock option exercise at $50.00") == ("Option Exercise (M)", False)
    assert InsiderHoldingsFeed._classify_form4_transaction("Conversion of derivative security") == ("Conversion (C)", False)
    assert InsiderHoldingsFeed._classify_form4_transaction("Restricted stock award grant") == ("Award/Grant (A)", False)
    assert InsiderHoldingsFeed._classify_form4_transaction("Charitable gift of common stock") == ("Gift (G)", False)
    assert InsiderHoldingsFeed._classify_form4_transaction("Disposition to issuer") == ("Issuer Disposition (D)", False)

    # 2. Verify live Form 4 with only M, F, A yields net_shares_flow == 0, NEUTRAL, and missing sharesOwned is None
    mock_non_open_summary = {
        "insiderTransactions": {
            "transactions": [
                {
                    "startDate": {"fmt": "2026-09-10"},
                    "filerName": "Jane Doe",
                    "filerRelation": "Chief Executive Officer",
                    "transactionText": "Stock option exercise",
                    "transactionCode": "M",
                    "shares": {"raw": 25000},
                    "value": {"raw": 1250000.0},
                    # sharesOwned intentionally omitted
                },
                {
                    "startDate": {"fmt": "2026-09-10"},
                    "filerName": "Jane Doe",
                    "filerRelation": "Chief Executive Officer",
                    "transactionText": "Shares withheld for tax liability",
                    "transactionCode": "F",
                    "shares": {"raw": 10000},
                    "value": {"raw": 1500000.0},
                    "sharesOwned": {"raw": 140000},
                },
                {
                    "startDate": {"fmt": "2026-09-01"},
                    "filerName": "John Smith",
                    "filerRelation": "Chief Financial Officer",
                    "transactionText": "Restricted stock grant",
                    "transactionCode": "A",
                    "shares": {"raw": 8000},
                    "value": {"raw": 0.0},
                },
                {
                    # startDate and value intentionally omitted
                    "filerName": "Alex Roe",
                    "filerRelation": "Director",
                    "transactionText": "Conversion of derivative security",
                    "transactionCode": "C",
                    "shares": {"raw": 5000},
                },
                {
                    "startDate": None,
                    "filerName": "Pat Lee",
                    "filerRelation": "Director",
                    "transactionCode": "X",
                    "shares": {"raw": 2000},
                    "value": None,
                },
                {
                    "startDate": {"raw": 1738540800},
                    "filerName": "Sam Kim",
                    "filerRelation": "Director",
                    "transactionCode": "O",
                    "shares": {"raw": 1000},
                    "value": {"raw": 25000.0},
                },
            ]
        }
    }

    async def fake_summary_non_open(symbol, modules):
        return mock_non_open_summary

    monkeypatch.setattr(market_data_client, "get_quote_summary", fake_summary_non_open)
    res_neutral = await InsiderHoldingsFeed.get_insider_transactions_async("AAPL")
    assert res_neutral["period"] == "Yahoo Finance (SEC Form 4)"
    assert res_neutral["is_fallback"] is False
    assert res_neutral["net_shares_flow"] == 0
    assert res_neutral["sentiment"] == "NEUTRAL"
    assert res_neutral["transactions"][0]["type"] == "Option Exercise (M)"
    assert res_neutral["transactions"][0]["is_open_market"] is False
    assert res_neutral["transactions"][0]["shares_owned"] is None
    assert res_neutral["transactions"][1]["type"] == "Tax Withholding (F)"
    assert res_neutral["transactions"][1]["shares_owned"] == 140000
    assert res_neutral["transactions"][2]["type"] == "Award/Grant (A)"
    assert res_neutral["transactions"][2]["shares_owned"] is None
    assert res_neutral["transactions"][2]["value"] == 0.0
    assert res_neutral["transactions"][2]["price"] == 0.0
    assert res_neutral["transactions"][3]["type"] == "Conversion (C)"
    assert res_neutral["transactions"][3]["date"] is None
    assert res_neutral["transactions"][3]["value"] is None
    assert res_neutral["transactions"][3]["price"] is None
    assert res_neutral["transactions"][4]["type"] == "Derivative Exercise (X)"
    assert res_neutral["transactions"][4]["date"] is None
    assert res_neutral["transactions"][4]["value"] is None
    assert res_neutral["transactions"][4]["price"] is None
    assert res_neutral["transactions"][5]["type"] == "Derivative Exercise (O)"
    assert res_neutral["transactions"][5]["date"] == "2025-02-03"
    assert res_neutral["transactions"][5]["value"] == 25000.0
    assert res_neutral["transactions"][5]["price"] == 25.0

    # 3. Verify NET BUYING and NET SELLING count only P and S
    mock_buying_summary = {
        "insiderTransactions": {
            "transactions": [
                {
                    "startDate": {"fmt": "2026-09-12"},
                    "filerName": "Director A",
                    "filerRelation": "Director",
                    "transactionCode": "P",
                    "shares": {"raw": 10000},
                    "value": {"raw": 1500000.0},
                },
                {
                    "startDate": {"fmt": "2026-09-11"},
                    "filerName": "Officer B",
                    "filerRelation": "EVP",
                    "transactionCode": "S",
                    "shares": {"raw": 3000},
                    "value": {"raw": 450000.0},
                },
                {
                    "startDate": {"fmt": "2026-09-10"},
                    "filerName": "Officer C",
                    "filerRelation": "SVP",
                    "transactionCode": "M",
                    "shares": {"raw": 50000},
                    "value": {"raw": 2000000.0},
                },
            ]
        }
    }

    async def fake_summary_buying(symbol, modules):
        return mock_buying_summary

    monkeypatch.setattr(market_data_client, "get_quote_summary", fake_summary_buying)
    res_buying = await InsiderHoldingsFeed.get_insider_transactions_async("AAPL")
    assert res_buying["net_shares_flow"] == 7000
    assert res_buying["sentiment"] == "NET BUYING"

    # 4. Verify fallback labels when upstream returns empty
    async def fake_summary_empty(symbol, modules):
        return {}

    monkeypatch.setattr(market_data_client, "get_quote_summary", fake_summary_empty)
    res_fallback = await InsiderHoldingsFeed.get_insider_transactions_async("AAPL")
    assert res_fallback["period"] == "Sample Fallback Data (Form 4)"
    assert res_fallback["is_fallback"] is True
    assert res_fallback["sentiment"] == "NET SELLING"


@pytest.mark.asyncio
async def test_institutional_holders_issue_1_missing_change_and_labels(monkeypatch):
    from app.feeds.insider_holdings import InsiderHoldingsFeed
    from app.feeds.market_data_client import market_data_client

    mock_hds_summary = {
        "institutionOwnership": {
            "ownershipList": [
                {
                    "organization": "The Vanguard Group, Inc.",
                    "position": {"raw": 1300000000},
                    "value": {"raw": 290000000000},
                    "pctHeld": {"raw": 0.085},
                    "reportDate": {"fmt": "2026-06-30"},
                    # positionChange and pctChange omitted -> must both be None, never 100000
                },
                {
                    "organization": "BlackRock, Inc.",
                    "position": {"raw": 1050000000},
                    "value": {"raw": 235000000000},
                    "pctHeld": {"raw": 0.068},
                    "positionChange": {"raw": -2500000},
                    "reportDate": {"fmt": "2026-06-30"},
                },
                {
                    "organization": "State Street Corporation",
                    "position": {"raw": 580000000},
                    "value": {"raw": 130000000000},
                    "pctHeld": {"raw": 0.038},
                    "pctChange": {"raw": 0.0365, "fmt": "3.65%"},
                    # reportDate omitted -> must be None, never 2026-06-30
                },
                {
                    "organization": "Closed Position Fund",
                    "position": {"raw": 0},
                    "value": {"raw": 0},
                    "pctHeld": {"raw": 0.0},
                    "pctChange": {"raw": -1.0},
                    "reportDate": None,
                },
                {
                    "organization": "Epoch Date Fund",
                    "position": {"raw": 100000000},
                    "value": {"raw": 20000000000},
                    "pctHeld": {"raw": 0.006},
                    "reportDate": {"raw": 1735603200},
                },
            ]
        }
    }

    async def fake_hds_live(symbol, modules):
        return mock_hds_summary

    monkeypatch.setattr(market_data_client, "get_quote_summary", fake_hds_live)
    hds_live = await InsiderHoldingsFeed.get_institutional_holders_async("AAPL")
    assert hds_live["source"] == "Yahoo Finance (SEC Form 13F)"
    assert hds_live["is_fallback"] is False
    assert hds_live["holders"][0]["change_shares"] is None
    assert hds_live["holders"][0]["change_pct"] is None
    assert hds_live["holders"][1]["change_shares"] == -2500000
    assert hds_live["holders"][1]["change_pct"] is None
    assert hds_live["holders"][2]["change_shares"] is None
    assert hds_live["holders"][2]["change_pct"] == 3.65
    assert hds_live["holders"][2]["date"] is None
    assert hds_live["holders"][3]["change_shares"] is None
    assert hds_live["holders"][3]["change_pct"] == -100.0
    assert hds_live["holders"][3]["date"] is None
    assert hds_live["holders"][4]["date"] == "2024-12-31"

    async def fake_hds_empty(symbol, modules):
        return {}

    monkeypatch.setattr(market_data_client, "get_quote_summary", fake_hds_empty)
    hds_fallback = await InsiderHoldingsFeed.get_institutional_holders_async("AAPL")
    assert hds_fallback["source"] == "Sample Fallback Data (Form 13F)"
    assert hds_fallback["is_fallback"] is True


@pytest.mark.asyncio
async def test_options_feed_skips_nonpositive_strikes_and_independent_put_greeks(monkeypatch):
    import time
    from app.feeds.options import OptionsFeed
    from app.feeds.market_data_client import market_data_client

    exp_ts = int(time.time() + 30 * 86400)
    mock_options = {
        "options": [
            {
                "expirationDate": exp_ts,
                "calls": [
                    {"strike": 0, "impliedVolatility": 0.30, "bid": 100.0, "ask": 101.0, "openInterest": 50, "volume": 10},
                    {"strike": -10, "impliedVolatility": 0.30, "bid": 100.0, "ask": 101.0, "openInterest": 50, "volume": 10},
                    {"strike": 100.0, "impliedVolatility": 0.20, "bid": 4.5, "ask": 4.7, "openInterest": 500, "volume": 120},
                ],
                "puts": [
                    {"strike": 0, "impliedVolatility": 0.60, "bid": 0.1, "ask": 0.2, "openInterest": 50, "volume": 10},
                    {"strike": 100.0, "impliedVolatility": 0.75, "bid": 8.2, "ask": 8.5, "openInterest": 600, "volume": 150},
                ],
            }
        ]
    }

    async def fake_get_options(symbol):
        return mock_options

    monkeypatch.setattr(market_data_client, "get_options_chain", fake_get_options)
    res = await OptionsFeed.get_options_chain_async("TEST", spot_price=100.0)
    strikes = [r["strike"] for r in res["chain"]]
    assert all(s > 0 for s in strikes)
    assert strikes == [100.0]
    row = res["chain"][0]
    assert row["call_iv"] == 0.20
    assert row["put_iv"] == 0.75
    # Because put_iv (0.75) != call_iv (0.20), put Greeks must diverge from call-IV parity
    assert row["call_gamma"] != row["put_gamma"]
    assert row["put_delta"] != round(row["call_delta"] - 1.0, 3)
    assert abs((row["call_delta"] - 1.0) - row["put_delta"]) > 0.005


@pytest.mark.asyncio
async def test_ai_research_missing_market_cap_safe_fcf_yield(monkeypatch):
    from app.feeds.ai_research import AIResearchFeed
    from app.feeds.market_data_client import market_data_client

    async def fake_summary(symbol, modules):
        return {
            "financialData": {
                "currentPrice": {"raw": 150.0},
                "targetMeanPrice": {"raw": 180.0},
                "freeCashflow": {"raw": 95000000000},
            },
            "defaultKeyStatistics": {},
            "summaryProfile": {"sector": "Technology"},
        }

    async def fake_quotes(symbols):
        # marketCap intentionally missing / None
        return [{"symbol": symbols[0], "regularMarketPrice": 150.0, "marketCap": None}]

    monkeypatch.setattr(market_data_client, "get_quote_summary", fake_summary)
    monkeypatch.setattr(market_data_client, "get_quotes", fake_quotes)

    memo = await AIResearchFeed.generate_research_memo_async("AAPL", spot_price=150.0)
    fcf_str = memo["valuation_assessment"]["free_cash_flow_yield"]
    fcf_val = float(fcf_str.rstrip("%"))
    assert fcf_val < 100.0
    assert fcf_val == 3.5


@pytest.mark.asyncio
async def test_eco_feed_accepts_fewer_than_five_live_events(monkeypatch):
    from app.feeds.eco import EcoFeed
    from app.feeds.market_data_client import market_data_client

    two_live_events = [
        {"time": "08:30 EST", "country": "US", "indicator": "Initial Jobless Claims", "period": "NOV", "actual": "215K", "consensus": "220K", "prior": "218K", "impact": "MED"},
        {"time": "10:00 EST", "country": "US", "indicator": "Existing Home Sales", "period": "OCT", "actual": "3.96M", "consensus": "3.95M", "prior": "3.84M", "impact": "LOW"},
    ]

    async def fake_calendar():
        return two_live_events

    monkeypatch.setattr(market_data_client, "get_economic_calendar", fake_calendar)
    feed = EcoFeed()
    events = await feed.get_events_async()
    assert len(events) == 2
    assert events[0]["indicator"] == "Initial Jobless Claims"


@pytest.mark.asyncio
async def test_news_feed_unescapes_html_entities():
    from app.feeds.news import NewsFeed

    rss_xml = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0">
      <channel>
        <item>
          <title>Fed&amp;apos;s Waller says &amp;#39;soft landing&amp;#39; &amp;lt;3% inflation on track</title>
          <pubDate>Mon, 10 Nov 2026 14:30:00 GMT</pubDate>
        </item>
      </channel>
    </rss>"""

    class DummyResponse:
        status = 200
        async def text(self):
            return rss_xml
        async def __aenter__(self):
            return self
        async def __aexit__(self, exc_type, exc, tb):
            return False

    class DummySession:
        def get(self, url, timeout=None):
            return DummyResponse()

    feed = NewsFeed()
    items = await feed._fetch_single_feed(DummySession(), "CNBC", "http://test/rss")
    assert len(items) == 1
    headline = items[0]["headline"]
    assert "&APOS;" not in headline
    assert "&#39;" not in headline
    assert "&LT;" not in headline
    assert "FED'S WALLER SAYS 'SOFT LANDING' <3% INFLATION ON TRACK" == headline


def test_tick_buffer_zero_counts_and_out_of_order_ticks():
    from app.engine.tick_buffer import TickBuffer

    tb = TickBuffer("BTCUSDT", max_ticks=100)
    # Ticks in the same minute bucket [1700000040 .. 1700000099]
    tb.add_tick(price=100.0, size=1.0, timestamp=1700000050.0)
    tb.add_tick(price=110.0, size=1.0, timestamp=1700000080.0)  # latest timestamp in bucket
    # Late out-of-order tick arriving with earlier timestamp in same minute bucket
    tb.add_tick(price=95.0, size=0.5, timestamp=1700000045.0)

    assert tb.get_recent_ticks(0) == []
    assert tb.get_recent_ticks(-5) == []
    assert tb.get_candles(0) == []
    assert tb.get_candles(-1) == []

    candles = tb.get_candles(limit=10)
    assert len(candles) == 1
    c = candles[0]
    # Earliest timestamp (1700000045.0) sets open=95.0; latest timestamp (1700000080.0) keeps close=110.0
    assert c["open"] == 95.0
    assert c["close"] == 110.0
    assert c["high"] == 110.0
    assert c["low"] == 95.0
    assert c["volume"] == 2.5


