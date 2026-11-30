import asyncio
import inspect
from collections import deque
from typing import Dict, List, Optional, Callable, Any
from datetime import datetime
from backend.app.schemas.schemas import Candle, MarketQuote
from backend.app.market_data.parquet_reader import ParquetDataReader
from backend.app.core.logging import logger

MAX_REPLAY_CANDLES = 50000

class ReplaySession:
    def __init__(self, session_id: str, owner_id: Optional[str] = None, user_id: Optional[str] = None):
        self.session_id: str = session_id
        self.owner_id: str = owner_id or user_id or "system"
        self.user_id: str = self.owner_id  # alias
        self.is_running: bool = False
        self.is_paused: bool = False
        self.current_symbol: str = "NIFTY50"
        self.timeframe: str = "1m"
        self.speed: float = 1.0  # seconds per candle = 1.0 / speed
        self.candles: List[Candle] = []
        self.current_index: int = 0
        self.subscribers: List[Callable[[MarketQuote], Any]] = []
        self._task: Optional[asyncio.Task] = None
        self.requested_start_date: Optional[str] = None
        self.total_available_candles: int = 0
        self.candles_loaded: int = 0
        self.is_truncated: bool = False
        self.max_replay_limit: int = MAX_REPLAY_CANDLES
        self.first_replay_timestamp: Optional[str] = None
        self.last_replay_timestamp: Optional[str] = None

    def verify_ownership(self, user_id: str) -> bool:
        return self.owner_id == user_id

    def load_dataset(self, symbol: str, start_date: Optional[str] = None, timeframe: str = "1m"):
        self.current_symbol = symbol
        self.timeframe = timeframe
        self.requested_start_date = start_date
        self.max_replay_limit = MAX_REPLAY_CANDLES

        buffer: deque[Candle] = deque(maxlen=MAX_REPLAY_CANDLES)
        total_count = 0
        needs_sort = False
        last_ts = None

        # Incrementally stream candles in batches so memory is strictly bounded by MAX_REPLAY_CANDLES + batch_size
        for batch in ParquetDataReader.iter_candles(
            symbol=symbol,
            start_date=start_date,
            timeframe=timeframe,
            batch_size=5000
        ):
            for candle in batch:
                total_count += 1
                if last_ts and candle.timestamp < last_ts:
                    needs_sort = True
                last_ts = candle.timestamp
                buffer.append(candle)

        self.total_available_candles = total_count
        self.is_truncated = total_count > MAX_REPLAY_CANDLES
        if self.is_truncated:
            logger.warning(
                f"Replay dataset for {symbol} ({total_count} candles) capped to latest {MAX_REPLAY_CANDLES} "
                f"to prevent unbounded memory growth in real-time replay session {self.session_id}."
            )

        candles = list(buffer)
        if needs_sort:
            candles.sort(key=lambda c: c.timestamp)

        self.candles = candles
        self.candles_loaded = len(self.candles)
        self.first_replay_timestamp = self.candles[0].timestamp if self.candles else None
        self.last_replay_timestamp = self.candles[-1].timestamp if self.candles else None
        self.current_index = 0
        logger.info(
            f"Loaded {self.candles_loaded} replay candles (total available: {self.total_available_candles}, "
            f"truncated: {self.is_truncated}) for {symbol} ({timeframe}) in session {self.session_id}"
        )

    async def start(self, symbol: str, start_date: Optional[str] = None, speed: float = 2.0, timeframe: str = "1m"):
        await self.stop()
        self.load_dataset(symbol, start_date, timeframe)
        self.speed = max(0.1, min(speed, 50.0))
        self.is_running = True
        self.is_paused = False
        self._task = asyncio.create_task(self._replay_loop())
        logger.info(f"Replay started for {symbol} in session {self.session_id} (owner: {self.owner_id}) at {self.speed}x speed")

    async def pause(self):
        self.is_paused = True
        logger.info(f"Replay paused in session {self.session_id} (owner: {self.owner_id})")

    async def resume(self):
        self.is_paused = False
        logger.info(f"Replay resumed in session {self.session_id} (owner: {self.owner_id})")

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
        logger.info(f"Replay stopped in session {self.session_id} (owner: {self.owner_id})")

    def set_speed(self, speed: float):
        self.speed = max(0.1, min(speed, 50.0))
        logger.info(f"Replay speed set to {self.speed}x in session {self.session_id} (owner: {self.owner_id})")

    def get_status(self) -> Dict[str, Any]:
        return {
            "session_id": self.session_id,
            "owner_id": self.owner_id,
            "symbol": self.current_symbol,
            "timeframe": self.timeframe,
            "speed": self.speed,
            "is_running": self.is_running,
            "is_paused": self.is_paused,
            "current_index": self.current_index,
            "total_candles": len(self.candles),
            "progress_pct": round((self.current_index / len(self.candles)) * 100.0, 2) if self.candles else 0.0,
            "requested_start_date": self.requested_start_date,
            "first_replay_timestamp": self.first_replay_timestamp,
            "last_replay_timestamp": self.last_replay_timestamp,
            "total_available_candles": self.total_available_candles,
            "candles_loaded": self.candles_loaded,
            "is_truncated": self.is_truncated,
            "max_replay_limit": self.max_replay_limit
        }

    def subscribe(self, callback: Callable[[MarketQuote], Any]):
        if callback not in self.subscribers:
            self.subscribers.append(callback)

    def unsubscribe(self, callback: Callable[[MarketQuote], Any]):
        if callback in self.subscribers:
            self.subscribers.remove(callback)

    async def _replay_loop(self):
        while self.is_running and self.current_index < len(self.candles):
            if self.is_paused:
                await asyncio.sleep(0.2)
                continue

            candle = self.candles[self.current_index]
            prev_candle = self.candles[self.current_index - 1] if self.current_index > 0 else candle

            change = round(candle.close - prev_candle.close, 2)
            change_pct = round((change / prev_candle.close) * 100.0, 2) if prev_candle.close else 0.0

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
                is_replay=True,
                session_id=self.session_id
            )

            # Broadcast to session subscribers
            for sub in list(self.subscribers):
                try:
                    if inspect.iscoroutinefunction(sub):
                        await sub(quote)
                    else:
                        sub(quote)
                except Exception as e:
                    logger.error(f"Error in replay subscriber callback: {e}")

            self.current_index += 1
            delay = 1.0 / self.speed
            await asyncio.sleep(delay)

        self.is_running = False
        logger.info(f"Replay finished for {self.current_symbol} in session {self.session_id}")


class MarketReplayManager:
    def __init__(self):
        self.sessions: Dict[str, ReplaySession] = {}
        self.global_subscribers: List[Callable[[MarketQuote], Any]] = []

    def get_or_create_session(self, session_id: str, owner_id: Optional[str] = None, user_id: Optional[str] = None) -> ReplaySession:
        owner = owner_id or user_id
        if not owner:
            raise PermissionError("Authenticated owner_id is required to access or create a replay session")

        if session_id in self.sessions:
            sess = self.sessions[session_id]
            # Strict ownership: ordinary users cannot access another user's session or system sessions
            if sess.owner_id != owner:
                raise PermissionError(f"User '{owner}' is not authorized to access session '{session_id}'")
            return sess

        sess = ReplaySession(session_id=session_id, owner_id=owner)
        # Forward session events to global subscribers
        async def forward_quote(quote: MarketQuote):
            for g_sub in list(self.global_subscribers):
                try:
                    if inspect.iscoroutinefunction(g_sub):
                        await g_sub(quote)
                    else:
                        g_sub(quote)
                except Exception as e:
                    logger.error(f"Error in global replay subscriber callback: {e}")
        sess.subscribe(forward_quote)
        self.sessions[session_id] = sess
        return sess

    def get_session(self, session_id: str, owner_id: str) -> ReplaySession:
        if session_id not in self.sessions:
            raise KeyError(f"Replay session '{session_id}' not found")
        sess = self.sessions[session_id]
        if sess.owner_id != owner_id:
            raise PermissionError(f"User '{owner_id}' is not authorized to access session '{session_id}'")
        return sess

    @property
    def is_running(self) -> bool:
        if "default" in self.sessions:
            return self.sessions["default"].is_running
        return False

    @property
    def is_paused(self) -> bool:
        if "default" in self.sessions:
            return self.sessions["default"].is_paused
        return False

    @property
    def current_symbol(self) -> str:
        if "default" in self.sessions:
            return self.sessions["default"].current_symbol
        return "NIFTY50"

    @property
    def speed(self) -> float:
        if "default" in self.sessions:
            return self.sessions["default"].speed
        return 1.0

    def subscribe(self, callback: Callable[[MarketQuote], Any]):
        if callback not in self.global_subscribers:
            self.global_subscribers.append(callback)

    def unsubscribe(self, callback: Callable[[MarketQuote], Any]):
        if callback in self.global_subscribers:
            self.global_subscribers.remove(callback)

    async def start(
        self,
        symbol: str,
        start_date: Optional[str] = None,
        speed: float = 2.0,
        timeframe: str = "1m",
        session_id: str = "default",
        owner_id: str = "system"
    ):
        sess = self.get_or_create_session(session_id, owner_id=owner_id)
        await sess.start(symbol, start_date, speed, timeframe)

    async def pause(self, session_id: str = "default", owner_id: str = "system"):
        sess = self.get_session(session_id, owner_id=owner_id)
        await sess.pause()

    async def resume(self, session_id: str = "default", owner_id: str = "system"):
        sess = self.get_session(session_id, owner_id=owner_id)
        await sess.resume()

    async def stop(self, session_id: str = "default", owner_id: str = "system"):
        sess = self.get_session(session_id, owner_id=owner_id)
        await sess.stop()

    def set_speed(self, speed: float, session_id: str = "default", owner_id: str = "system"):
        sess = self.get_session(session_id, owner_id=owner_id)
        sess.set_speed(speed)

    def get_status(self, session_id: str = "default", owner_id: str = "system") -> Dict[str, Any]:
        sess = self.get_session(session_id, owner_id=owner_id)
        return sess.get_status()

    async def stop_all(self):
        for sess in list(self.sessions.values()):
            await sess.stop()
        logger.info("All replay sessions stopped")

# Global singleton
replay_manager = MarketReplayManager()
