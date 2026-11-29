import asyncio
from typing import Optional
from contextlib import asynccontextmanager
from fastapi import FastAPI, WebSocket, WebSocketDisconnect, Query, status
from fastapi.middleware.cors import CORSMiddleware
from backend.app.config import settings
from backend.app.database import engine, Base, SessionLocal
from backend.app.core.logging import logger
from backend.app.core.security import decode_access_token, verify_cognito_token
from backend.app.websocket.manager import ws_manager
from backend.app.market_data.replay import replay_manager
from backend.app.api.routes.market import seed_instruments_if_empty

# Include all route modules
from backend.app.api.routes.auth import router as auth_router
from backend.app.api.routes.market import router as market_router
from backend.app.api.routes.watchlists import router as watchlists_router
from backend.app.api.routes.strategies import router as strategies_router
from backend.app.api.routes.backtests import router as backtests_router
from backend.app.api.routes.orders import router as orders_router
from backend.app.api.routes.portfolio import router as portfolio_router
from backend.app.api.routes.analytics import router as analytics_router
from backend.app.api.routes.historical import router as historical_router


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup: create DB tables if not present
    logger.info("Initializing AlgoSphere database tables...")
    Base.metadata.create_all(bind=engine)
    
    db = SessionLocal()
    try:
        seed_instruments_if_empty(db)
    finally:
        db.close()

    # Wire replay manager to broadcast quotes directly through ws_manager
    async def on_replay_quote(quote):
        await ws_manager.broadcast_quote(quote)

    replay_manager.subscribe(on_replay_quote)
    logger.info("AlgoSphere backend service started successfully.")
    yield
    # Shutdown
    await replay_manager.stop_all()
    logger.info("AlgoSphere backend service stopped.")


app = FastAPI(
    title="AlgoSphere API",
    description="Full-Stack Algorithmic Trading Research & Paper-Trading Platform",
    version="1.0.0",
    lifespan=lifespan
)

# CORS configuration
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS if settings.CORS_ORIGINS else ["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# API Routers under /api/v1
app.include_router(auth_router, prefix="/api/v1")
app.include_router(market_router, prefix="/api/v1")
app.include_router(watchlists_router, prefix="/api/v1")
app.include_router(strategies_router, prefix="/api/v1")
app.include_router(backtests_router, prefix="/api/v1")
app.include_router(orders_router, prefix="/api/v1")
app.include_router(portfolio_router, prefix="/api/v1")
app.include_router(analytics_router, prefix="/api/v1")
app.include_router(historical_router, prefix="/api/v1")


@app.get("/health")
@app.get("/api/v1/health")
def health_check():
    return {
        "status": "healthy",
        "service": "AlgoSphere Trading Platform",
        "environment": settings.ENVIRONMENT,
        "mode": "PAPER_TRADING_ONLY",
        "real_broker_connected": False
    }


@app.websocket("/ws/market")
async def websocket_market_endpoint(
    websocket: WebSocket,
    token: Optional[str] = Query(None)
):
    # Authenticate WebSocket connection via verified access token
    auth_token = token
    if not auth_token:
        auth_header = websocket.headers.get("authorization")
        if auth_header and auth_header.startswith("Bearer "):
            auth_token = auth_header.split(" ")[1]
        elif "token" in websocket.query_params:
            auth_token = websocket.query_params["token"]
        elif "access_token" in websocket.query_params:
            auth_token = websocket.query_params["access_token"]

    if not auth_token:
        logger.warning("Rejecting unauthenticated WebSocket connection: token missing")
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return

    try:
        if settings.USE_COGNITO:
            payload = verify_cognito_token(auth_token)
            user_id = payload.get("sub") or payload.get("cognito:username")
        else:
            payload = decode_access_token(auth_token)
            user_id = payload.get("sub")

        if not user_id:
            logger.warning("Rejecting WebSocket connection: invalid sub claim")
            await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
            return
    except Exception as e:
        logger.warning(f"Rejecting WebSocket connection: authentication failed ({e})")
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return

    await ws_manager.connect(websocket, user_id=str(user_id))
    try:
        while True:
            data = await websocket.receive_json()
            action = data.get("action")
            if action == "subscribe":
                symbols = data.get("symbols", [])
                ws_manager.subscribe(websocket, symbols)
            elif action == "unsubscribe":
                symbols = data.get("symbols", [])
                ws_manager.unsubscribe(websocket, symbols)
            elif action == "subscribe_replay":
                session_id = data.get("session_id")
                if session_id:
                    success, msg = ws_manager.subscribe_replay(websocket, str(session_id))
                    if not success:
                        await websocket.send_json({
                            "type": "ERROR",
                            "error": "UNAUTHORIZED_REPLAY_SUBSCRIPTION",
                            "message": msg
                        })
                    else:
                        await websocket.send_json({
                            "type": "SUBSCRIBED_REPLAY",
                            "session_id": str(session_id),
                            "message": msg
                        })
            elif action == "unsubscribe_replay":
                session_id = data.get("session_id")
                if session_id:
                    ws_manager.unsubscribe_replay(websocket, str(session_id))
                    await websocket.send_json({
                        "type": "UNSUBSCRIBED_REPLAY",
                        "session_id": str(session_id)
                    })
            elif action == "ping":
                await websocket.send_json({"type": "pong"})
    except WebSocketDisconnect:
        ws_manager.disconnect(websocket)
    except Exception as e:
        logger.warning(f"WebSocket client exception: {e}")
        ws_manager.disconnect(websocket)
