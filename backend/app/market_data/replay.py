import asyncio
from typing import Dict, List, Optional, Callable
from datetime import datetime
from backend.app.schemas.schemas import Candle, MarketQuote
from backend.app.market_data.parquet_reader import ParquetDataReader
from backend.app.core.logging import logger

class MarketReplayManager:
    def __init__(self):
        self.is_running: bool = False
        self.is_paused: bool = False
        self.current_symbol: str = "NIFTY50"
        self.timeframe: str = "1m"
        self.speed: float = 1.0  # seconds per candle = 1.0 / speed
        self.candles: List[Candle] = []
        self.current_index: int = 0
        self.subscribers: List[Callable[[MarketQuote], None]] = []
        self._task: Optional[asyncio.Task] = None

    def load_dataset(self, symbol: str, start_date: Optional[str] = None, timeframe: str = "1m"):
        self.current_symbol = symbol
        self.timeframe = timeframe
        self.candles = ParquetDataReader.load_candles(
            symbol=symbol,
            start_date=start_date,
            timeframe=timeframe
        )
        self.current_index = 0
        logger.info(f"Loaded {len(self.candles)} replay candles for {symbol} ({timeframe})")

    async def start(self, symbol: str, start_date: Optional[str] = None, speed: float = 2.0, timeframe: str = "1m"):
        await self.stop()
        self.load_dataset(symbol, start_date, timeframe)
        self.speed = max(0.1, min(speed, 50.0))
        self.is_running = True
        self.is_paused = False
        self._task = asyncio.create_task(self._replay_loop())
        logger.info(f"Replay started for {symbol} at {self.speed}x speed")

    async def pause(self):
        self.is_paused = True
        logger.info("Replay paused")

    async def resume(self):
        self.is_paused = False
        logger.info("Replay resumed")

    async def stop(self):
        self.is_running = False
        self.is_paused = False
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        self._task = None
        logger.info("Replay stopped")

    def set_speed(self, speed: float):
        self.speed = max(0.1, min(speed, 50.0))
        logger.info(f"Replay speed set to {self.speed}x")

    def subscribe(self, callback: Callable[[MarketQuote], None]):
        if callback not in self.subscribers:
            self.subscribers.append(callback)

    def unsubscribe(self, callback: Callable[[MarketQuote], None]):
        if callback in self.subscribers:
            self.subscribers.remove(callback)

    async def _replay_loop(self):
        while self.is_running and self.current_index < len(self.candles):
            if self.is_paused:
                await asyncio.sleep(0.5)
                continue

            candle = self.candles[self.current_index]
            prev_close = self.candles[self.current_index - 1].close if self.current_index > 0 else candle.open
            change = round(candle.close - prev_close, 2)
            change_pct = round((change / prev_close) * 100.0, 2) if prev_close else 0.0

            quote = MarketQuote(
                symbol=self.current_symbol,
                last_price=candle.close,
                open=candle.open,
                high=candle.high,
                low=candle.low,
                close=candle.close,
                change=change,
                change_pct=change_pct,
                volume=candle.volume,
                timestamp=candle.timestamp,
                is_replay=True
            )

            # Broadcast to subscribers
            for sub in list(self.subscribers):
                try:
                    if asyncio.iscoroutinefunction(sub):
                        await sub(quote)
                    else:
                        sub(quote)
                except Exception as e:
                    logger.error(f"Error in replay subscriber callback: {e}")

            self.current_index += 1
            delay = 1.0 / self.speed
            await asyncio.sleep(delay)

        self.is_running = False
        logger.info(f"Replay finished for {self.current_symbol}")

# Global singleton
replay_manager = MarketReplayManager()
