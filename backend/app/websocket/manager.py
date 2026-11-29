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

    async def connect(self, websocket: WebSocket):
        await websocket.accept()
        self.active_connections.append(websocket)
        logger.info(f"WebSocket client connected. Active connections: {len(self.active_connections)}")

    def disconnect(self, websocket: WebSocket):
        if websocket in self.active_connections:
            self.active_connections.remove(websocket)
        for symbol, subs in self.subscriptions.items():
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

    async def broadcast_quote(self, quote: MarketQuote):
        s_clean = quote.symbol.upper()
        targets = self.subscriptions.get(s_clean, set())
        # Also broadcast to clients that haven't filtered or subscribed to all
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
