import pytest
from app.engine.orderbook import OrderBook

def test_orderbook_sorting_and_totals():
    ob = OrderBook("BTCUSDT", max_depth=5)
    bids = [[60000.0, 1.0], [60100.0, 0.5], [59900.0, 2.0]]
    asks = [[60200.0, 1.5], [60150.0, 0.8], [60300.0, 3.0]]

    ob.update_levels(bids, asks, update_id=101)
    snapshot = ob.get_snapshot()

    assert snapshot["symbol"] == "BTCUSDT"
    assert snapshot["best_bid"] == 60100.0
    assert snapshot["best_ask"] == 60150.0
    assert snapshot["spread"] == 50.0

    # Ensure bids are sorted descending
    assert snapshot["bids"][0]["price"] == 60100.0
    assert snapshot["bids"][1]["price"] == 60000.0
    assert snapshot["bids"][2]["price"] == 59900.0
    assert snapshot["bids"][0]["total"] == 0.5
    assert snapshot["bids"][1]["total"] == 1.5

    # Ensure asks are sorted ascending
    assert snapshot["asks"][0]["price"] == 60150.0
    assert snapshot["asks"][1]["price"] == 60200.0
    assert snapshot["asks"][2]["price"] == 60300.0


def test_thread_safe_orderbook_and_tick_buffer():
    import threading
    from app.engine.tick_buffer import TickBuffer

    ob = OrderBook("BTCUSDT", max_depth=10)
    tb = TickBuffer("BTCUSDT", max_ticks=500)
    errors = []

    def writer():
        try:
            for i in range(200):
                p = 60000.0 + (i % 50)
                tb.add_tick(price=p, size=1.25, side="buy", timestamp=1700000000.0 + i * 15)
                ob.update_levels([[p - 1.0, 1.0], [p - 2.0, 2.0]], [[p + 1.0, 1.5], [p + 2.0, 2.5]], update_id=i)
        except Exception as e:
            errors.append(e)

    def reader():
        try:
            for _ in range(200):
                _ = tb.get_candles(limit=100)
                _ = tb.get_recent_ticks(count=20)
                _ = ob.get_snapshot()
        except Exception as e:
            errors.append(e)

    threads = [threading.Thread(target=writer) for _ in range(3)] + [threading.Thread(target=reader) for _ in range(3)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert errors == [], f"Thread-safety errors encountered: {errors}"


def test_orderbook_unsorted_max_depth_zero_negative_filter_and_stale_update_id():
    ob = OrderBook("ETHUSDT", max_depth=3)

    # Unsorted input with > max_depth levels plus zero and negative sizes
    raw_bids = [
        [2500.0, 1.0],
        [2550.0, 2.0],
        [2700.0, 0.0],    # zero size -> must be filtered out
        [2800.0, -1.5],   # negative size -> must be filtered out
        [2510.0, 1.5],
        [2600.0, 0.5],    # true best bid
        [2580.0, 1.2],
    ]
    raw_asks = [
        [2650.0, 1.0],
        [2640.0, 2.0],
        [2590.0, 0.0],    # zero size -> must be filtered out
        [2585.0, -3.0],   # negative size -> must be filtered out
        [2610.0, 0.75],   # true best ask
        [2630.0, 1.5],
        [2620.0, 1.25],
    ]

    ob.update_levels(raw_bids, raw_asks, update_id=200)
    snap = ob.get_snapshot()

    assert snap["update_id"] == 200
    assert len(snap["bids"]) == 3
    assert len(snap["asks"]) == 3
    assert [b["price"] for b in snap["bids"]] == [2600.0, 2580.0, 2550.0]
    assert [a["price"] for a in snap["asks"]] == [2610.0, 2620.0, 2630.0]
    assert snap["best_bid"] == 2600.0
    assert snap["best_ask"] == 2610.0
    assert snap["spread"] == 10.0

    # Stale update_id < last_update_id must be ignored completely
    ob.update_levels([[2000.0, 5.0]], [[3000.0, 5.0]], update_id=199)
    snap_after_stale = ob.get_snapshot()
    assert snap_after_stale["update_id"] == 200
    assert snap_after_stale["best_bid"] == 2600.0
    assert snap_after_stale["best_ask"] == 2610.0

