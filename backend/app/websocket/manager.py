import asyncio
from typing import Any, Dict, List, Optional, Set, Tuple
from fastapi import WebSocket
from backend.app.config import settings
from backend.app.schemas.schemas import MarketQuote
from backend.app.core.logging import logger


class ConnectionManager:
    def __init__(self, send_timeout_seconds: float = 1.5, max_consecutive_drops: int = 3):
        self.active_connections: List[WebSocket] = []
        self.connection_users: Dict[WebSocket, str] = {}
        self.connection_emails: Dict[WebSocket, str] = {}
        self.subscriptions: Dict[str, Set[WebSocket]] = {}
        self.replay_subscriptions: Dict[str, Set[WebSocket]] = {}
        self._send_timeout_seconds = send_timeout_seconds
        self._max_consecutive_drops = max_consecutive_drops
        self._drop_streaks: Dict[WebSocket, int] = {}
        self.metrics: Dict[str, int] = {
            "fanout_sent": 0,
            "fanout_dropped": 0,
            "fanout_blocked_unauthorized": 0,
            "slow_consumer_disconnects": 0,
        }

    async def connect(self, websocket: WebSocket, user_id: str, user_email: Optional[str] = None):
        await websocket.accept()
        self.active_connections.append(websocket)
        self.connection_users[websocket] = user_id
        if user_email:
            self.connection_emails[websocket] = user_email.strip().lower()
        self._drop_streaks[websocket] = 0
        logger.info(
            "WebSocket client authenticated & connected (user: %s). Active: %d",
            user_id,
            len(self.active_connections),
        )

    def disconnect(self, websocket: WebSocket):
        if websocket in self.active_connections:
            self.active_connections.remove(websocket)
        self.connection_users.pop(websocket, None)
        self.connection_emails.pop(websocket, None)
        self._drop_streaks.pop(websocket, None)
        for subs in self.subscriptions.values():
            subs.discard(websocket)
        for subs in self.replay_subscriptions.values():
            subs.discard(websocket)
        logger.info("WebSocket client disconnected. Remaining: %d", len(self.active_connections))

    @staticmethod
    def _normalize_key(symbol_or_key: str) -> str:
        clean = symbol_or_key.strip()
        return clean if "|" in clean else clean.upper()

    def subscribe(self, websocket: WebSocket, symbols: List[str]):
        for s in symbols:
            s_clean = self._normalize_key(s)
            if not s_clean:
                continue
            if s_clean not in self.subscriptions:
                self.subscriptions[s_clean] = set()
            self.subscriptions[s_clean].add(websocket)
        logger.info("Client subscribed to: %s", symbols)

    def unsubscribe(self, websocket: WebSocket, symbols: List[str]):
        for s in symbols:
            s_clean = self._normalize_key(s)
            for cand in {s_clean, s.strip().upper()}:
                if cand in self.subscriptions:
                    self.subscriptions[cand].discard(websocket)

    def get_active_symbols(self) -> List[str]:
        return [sym for sym, subs in self.subscriptions.items() if subs]

    def get_metrics(self) -> Dict[str, int]:
        return {
            **self.metrics,
            "active_connections": len(self.active_connections),
            "distinct_users": len(set(self.connection_users.values())),
            "active_subscriptions": len(self.get_active_symbols()),
        }

    def is_socket_authorized_for_source(self, websocket: WebSocket, source: str) -> bool:
        """
        Enforces multi-user market-data distribution governance.
        - SYNTHETIC_SAMPLE_FEED: always authorized for academic multi-user demos.
        - UPSTOX_MARKET_FEED_V3: requires MARKET_DATA_DISTRIBUTION_AUTHORIZED=true
          for multi-user distribution; otherwise restricted to private owner account.
        """
        if source != "UPSTOX_MARKET_FEED_V3":
            return True
        if settings.MARKET_DATA_DISTRIBUTION_AUTHORIZED:
            return True

        owner_email = (settings.MARKET_DATA_FEED_OWNER_EMAIL or "").strip().lower()
        sock_email = self.connection_emails.get(websocket, "")
        if owner_email:
            return bool(sock_email and sock_email == owner_email)

        if settings.ENVIRONMENT.lower() in ("production", "prod"):
            return False

        # In local/dev single-user testing without owner email explicitly set,
        # permit only when a single distinct authenticated user is connected.
        distinct_users = set(self.connection_users.values())
        return len(distinct_users) <= 1

    async def _safe_send_json(self, websocket: WebSocket, payload: Dict[str, Any]) -> bool:
        try:
            await asyncio.wait_for(websocket.send_json(payload), timeout=self._send_timeout_seconds)
            self._drop_streaks[websocket] = 0
            self.metrics["fanout_sent"] += 1
            return True
        except asyncio.TimeoutError:
            self.metrics["fanout_dropped"] += 1
            streak = self._drop_streaks.get(websocket, 0) + 1
            self._drop_streaks[websocket] = streak
            if streak >= self._max_consecutive_drops:
                self.metrics["slow_consumer_disconnects"] += 1
                logger.warning(
                    "Disconnecting slow WebSocket consumer (user=%s) after %d timeouts",
                    self.connection_users.get(websocket),
                    streak,
                )
                self.disconnect(websocket)
                try:
                    await websocket.close(code=1008, reason="Slow consumer backpressure timeout")
                except Exception:
                    pass
            return False
        except Exception as exc:
            self.metrics["fanout_dropped"] += 1
            logger.warning("Failed sending WebSocket frame to client: %s", exc)
            self.disconnect(websocket)
            return False

    def subscribe_replay(self, websocket: WebSocket, session_id: str) -> Tuple[bool, str]:
        user_id = self.connection_users.get(websocket)
        if not user_id:
            return False, "Unauthenticated WebSocket connection"

        from backend.app.market_data.replay import replay_manager
        try:
            replay_manager.get_session(session_id, owner_id=user_id)
        except KeyError:
            return False, f"Replay session '{session_id}' not found"
        except PermissionError:
            logger.warning("Unauthorized replay WebSocket subscription attempt: user '%s' on session '%s'", user_id, session_id)
            return False, f"Unauthorized: Replay session '{session_id}' is owned by another user"

        if session_id not in self.replay_subscriptions:
            self.replay_subscriptions[session_id] = set()
        self.replay_subscriptions[session_id].add(websocket)
        logger.info("User '%s' subscribed to replay session: %s", user_id, session_id)
        return True, f"Subscribed to replay session '{session_id}'"

    def unsubscribe_replay(self, websocket: WebSocket, session_id: str):
        if session_id in self.replay_subscriptions:
            self.replay_subscriptions[session_id].discard(websocket)

    async def broadcast_quote(self, quote: MarketQuote):
        if quote.is_replay:
            if not quote.session_id:
                logger.debug("Replay quote omitted: missing session_id")
                return
            targets = self.replay_subscriptions.get(quote.session_id, set())
            payload = {
                "type": "REPLAY_QUOTE_UPDATE",
                "session_id": quote.session_id,
                "data": quote.model_dump(),
            }
            for ws in list(targets):
                await self._safe_send_json(ws, payload)
            return

        s_clean = quote.symbol.upper()
        targets = self.subscriptions.get(s_clean, set())
        payload = {"type": "QUOTE_UPDATE", "data": quote.model_dump()}
        for ws in list(targets) or list(self.active_connections):
            await self._safe_send_json(ws, payload)

    async def broadcast_market_event(self, event: dict):
        """Fan out normalized live/synthetic market events with backpressure & distribution gating."""
        source = str(event.get("source") or "")
        if source not in ("UPSTOX_MARKET_FEED_V3", "SYNTHETIC_SAMPLE_FEED"):
            return
        symbol = str(event.get("symbol") or event.get("trading_symbol") or "").strip().upper()
        raw_key = str(event.get("instrument_key") or "").strip()
        targets = set(self.subscriptions.get(symbol, set())) if symbol else set()
        if raw_key:
            targets.update(self.subscriptions.get(raw_key, set()))
            targets.update(self.subscriptions.get(raw_key.upper(), set()))
        payload = {"type": "MARKET_DATA_UPDATE", "data": event}
        for ws in list(targets):
            if not self.is_socket_authorized_for_source(ws, source):
                self.metrics["fanout_blocked_unauthorized"] += 1
                continue
            await self._safe_send_json(ws, payload)


ws_manager = ConnectionManager()
