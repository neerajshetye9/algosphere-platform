from typing import List, Dict, Set
from fastapi import WebSocket
from backend.app.schemas.schemas import MarketQuote
from backend.app.core.logging import logger

class ConnectionManager:
    def __init__(self):
        # Active connections
        self.active_connections: List[WebSocket] = []
        # symbol -> Set of WebSockets
        self.subscriptions: Dict[str, Set[WebSocket]] = {}
        # session_id -> Set of WebSockets for replay data isolation
        self.replay_subscriptions: Dict[str, Set[WebSocket]] = {}

    async def connect(self, websocket: WebSocket):
        await websocket.accept()
        self.active_connections.append(websocket)
        logger.info(f"WebSocket client connected. Active connections: {len(self.active_connections)}")

    def disconnect(self, websocket: WebSocket):
        if websocket in self.active_connections:
            self.active_connections.remove(websocket)
        for symbol, subs in self.subscriptions.items():
            subs.discard(websocket)
        for session_id, subs in self.replay_subscriptions.items():
            subs.discard(websocket)
        logger.info(f"WebSocket client disconnected. Remaining: {len(self.active_connections)}")

    def subscribe(self, websocket: WebSocket, symbols: List[str]):
        for s in symbols:
            s_clean = s.upper()
            if s_clean not in self.subscriptions:
                self.subscriptions[s_clean] = set()
            self.subscriptions[s_clean].add(websocket)
        logger.info(f"Client subscribed to: {symbols}")

    def unsubscribe(self, websocket: WebSocket, symbols: List[str]):
        for s in symbols:
            s_clean = s.upper()
            if s_clean in self.subscriptions:
                self.subscriptions[s_clean].discard(websocket)

    def subscribe_replay(self, websocket: WebSocket, session_id: str):
        if session_id not in self.replay_subscriptions:
            self.replay_subscriptions[session_id] = set()
        self.replay_subscriptions[session_id].add(websocket)
        logger.info(f"Client subscribed to replay session: {session_id}")

    def unsubscribe_replay(self, websocket: WebSocket, session_id: str):
        if session_id in self.replay_subscriptions:
            self.replay_subscriptions[session_id].discard(websocket)

    async def broadcast_quote(self, quote: MarketQuote):
        # Replay quotes must never leak to general market subscribers
        if quote.is_replay:
            if not quote.session_id:
                logger.debug("Replay quote omitted: missing session_id")
                return
            targets = self.replay_subscriptions.get(quote.session_id, set())
            payload = {
                "type": "REPLAY_QUOTE_UPDATE",
                "session_id": quote.session_id,
                "data": quote.model_dump()
            }
            for ws in list(targets):
                try:
                    await ws.send_json(payload)
                except Exception as e:
                    logger.warning(f"Failed to send replay quote to client: {e}")
                    self.disconnect(ws)
            return

        s_clean = quote.symbol.upper()
        targets = self.subscriptions.get(s_clean, set())
        # Also broadcast live quotes to clients that haven't filtered or subscribed to all
        payload = {
            "type": "QUOTE_UPDATE",
            "data": quote.model_dump()
        }
        for ws in list(targets) or list(self.active_connections):
            try:
                await ws.send_json(payload)
            except Exception as e:
                logger.warning(f"Failed to send to client: {e}")
                self.disconnect(ws)

ws_manager = ConnectionManager()
