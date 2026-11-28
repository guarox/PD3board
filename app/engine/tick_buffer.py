import threading
import time
from collections import deque
from typing import List, Dict, Any, Optional
from dataclasses import dataclass, asdict

@dataclass
class Tick:
    timestamp: float
    price: float
    size: float
    side: str  # "buy" or "sell"

@dataclass
class Candle:
    time: int
    open: float
    high: float
    low: float
    close: float
    volume: float
    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

class TickBuffer:
    """
    Circular tick buffer storing high-frequency trade ticks
    and synthesizing minute-based OHLCV candles.
    """
    def __init__(self, symbol: str, max_ticks: int = 2000):
        self.symbol = symbol
        self.max_ticks = max_ticks
        self.ticks = deque(maxlen=max_ticks)
        self.candles: Dict[int, Candle] = {}
        self._candle_bounds: Dict[int, List[float]] = {}
        self._lock = threading.RLock()

    def add_tick(self, price: float, size: float, side: str = "buy", timestamp: Optional[float] = None) -> Tick:
        with self._lock:
            ts = timestamp if timestamp is not None else time.time()
            tick = Tick(timestamp=ts, price=price, size=size, side=side)
            self.ticks.append(tick)

            # Aggregate into 1-minute candle
            minute_bucket = int(ts // 60) * 60
            if minute_bucket not in self.candles:
                self.candles[minute_bucket] = Candle(
                    time=minute_bucket,
                    open=price,
                    high=price,
                    low=price,
                    close=price,
                    volume=size
                )
                self._candle_bounds[minute_bucket] = [ts, ts]
            else:
                c = self.candles[minute_bucket]
                bounds = self._candle_bounds.get(minute_bucket)
                if bounds is None:
                    open_ts = float(minute_bucket)
                    close_ts = float(minute_bucket)
                    bounds = [open_ts, close_ts]
                    self._candle_bounds[minute_bucket] = bounds
                if ts < bounds[0]:
                    c.open = price
                    bounds[0] = ts
                if ts >= bounds[1]:
                    c.close = price
                    bounds[1] = ts
                c.high = max(c.high, price)
                c.low = min(c.low, price)
                c.volume += size

            if len(self.candles) > 3000:
                oldest_keys = sorted(self.candles.keys())[:-2500]
                for old_k in oldest_keys:
                    del self.candles[old_k]
                    self._candle_bounds.pop(old_k, None)
            return tick

    def upsert_candles(self, candles: List[Candle], max_candles: int = 3000) -> None:
        with self._lock:
            for candle in candles:
                self.candles[candle.time] = candle
                self._candle_bounds[candle.time] = [float(candle.time), float(candle.time) + 59.999]
            if len(self.candles) > max_candles:
                keep = max(1, max_candles - 500) if max_candles > 500 else max_candles
                oldest_keys = sorted(self.candles.keys())[:-keep]
                for old_k in oldest_keys:
                    del self.candles[old_k]
                    self._candle_bounds.pop(old_k, None)

    def get_recent_ticks(self, count: int = 50) -> List[Dict[str, Any]]:
        if count <= 0:
            return []
        with self._lock:
            return [asdict(t) for t in list(self.ticks)[-count:]]

    def get_candles(self, limit: int = 2500) -> List[Dict[str, Any]]:
        if limit <= 0:
            return []
        with self._lock:
            sorted_times = sorted(self.candles.keys())[-limit:]
            return [asdict(self.candles[t]) for t in sorted_times]
