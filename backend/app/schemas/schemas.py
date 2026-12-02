from typing import List, Optional, Any, Dict
from pydantic import BaseModel, EmailStr, Field, ConfigDict
from datetime import datetime


# ----------------- Auth & User Schemas -----------------
class UserCreate(BaseModel):
    email: EmailStr
    password: str = Field(..., min_length=6)
    full_name: str = Field(..., min_length=2)


class UserLogin(BaseModel):
    email: EmailStr
    password: str


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user_id: str
    email: str
    full_name: str


class UserPreferenceUpdate(BaseModel):
    default_timeframe: Optional[str] = "5m"
    theme: Optional[str] = "dark"
    initial_capital: Optional[float] = 1000000.0
    brokerage_mode: Optional[str] = None
    custom_brokerage_flat: Optional[float] = Field(default=None, ge=0.0, le=5000.0)
    custom_brokerage_pct: Optional[float] = Field(default=None, ge=0.0, le=5.0)
    custom_delivery_flat: Optional[float] = Field(default=None, ge=0.0, le=5000.0)
    custom_delivery_pct: Optional[float] = Field(default=None, ge=0.0, le=5.0)
    custom_options_flat: Optional[float] = Field(default=None, ge=0.0, le=5000.0)


class UserResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    email: str
    full_name: str
    is_active: bool
    is_superuser: bool = False
    created_at: datetime
    default_timeframe: str = "5m"
    theme: str = "dark"
    brokerage_mode: str = "ZERODHA_STANDARD"
    custom_brokerage_flat: float = 20.0
    custom_brokerage_pct: float = 0.03
    custom_delivery_flat: float = 0.0
    custom_delivery_pct: float = 0.0
    custom_options_flat: float = 20.0


# ----------------- Market & Instrument Schemas -----------------
class InstrumentSchema(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    symbol: str
    name: str
    exchange: str
    asset_class: str
    tick_size: float
    lot_size: int


class Candle(BaseModel):
    timestamp: str  # ISO 8601 or YYYY-MM-DD HH:MM:SS
    open: float
    high: float
    low: float
    close: float
    volume: float
    open_interest: Optional[float] = None
    is_derived: Optional[bool] = False


class MarketQuote(BaseModel):
    symbol: str
    last_price: float
    open: float
    high: float
    low: float
    close: float
    change: float
    change_pct: float
    volume: float
    timestamp: str
    is_replay: bool = False
    session_id: Optional[str] = None


# ----------------- Watchlist Schemas -----------------
class WatchlistCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    symbols: Optional[List[str]] = []


class WatchlistUpdate(BaseModel):
    name: str


class WatchlistItemAdd(BaseModel):
    symbol: str
    instrument_key: Optional[str] = None
    exchange: Optional[str] = "NSE"
    segment: Optional[str] = "NSE_EQ"


class WatchlistItemDetail(BaseModel):
    symbol: str
    instrument_key: Optional[str] = None
    exchange: str = "NSE"
    segment: str = "NSE_EQ"
    instrument_type: str = "EQ"
    lot_size: int = 1


class WatchlistResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    symbols: List[str]
    items: List[WatchlistItemDetail] = []
    created_at: datetime


# ----------------- Strategy Engine Schemas -----------------
class IndicatorCondition(BaseModel):
    indicator: str  # e.g., "EMA", "SMA", "RSI", "MACD", "VWAP", "PRICE"
    params: Dict[str, Any] = {}  # e.g., {"period": 9} or {"period": 14}
    operator: str  # "CROSSES_ABOVE", "CROSSES_BELOW", "GREATER_THAN", "LESS_THAN", "EQUALS"
    compare_to: str  # "INDICATOR" or "VALUE"
    compare_indicator: Optional[str] = None
    compare_params: Optional[Dict[str, Any]] = None
    compare_value: Optional[float] = None


class ConditionGroup(BaseModel):
    logic: str = "AND"  # "AND" or "OR"
    conditions: List[IndicatorCondition]


class StrategyCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    description: Optional[str] = ""
    instrument: str
    exchange: str = "NSE"
    timeframe: str = "5m"
    entry_conditions: ConditionGroup
    exit_conditions: ConditionGroup
    stop_loss_pct: float = Field(default=1.5, ge=0.1, le=50.0)
    target_pct: float = Field(default=3.0, ge=0.1, le=100.0)
    position_size: int = Field(default=10, ge=1)


class StrategyResponse(StrategyCreate):
    model_config = ConfigDict(from_attributes=True)

    id: str
    user_id: str
    is_active: bool
    created_at: datetime
    updated_at: datetime


# ----------------- Backtesting Schemas -----------------
class BacktestRequest(BaseModel):
    strategy_id: Optional[str] = None
    strategy_config: Optional[StrategyCreate] = None
    symbol: str
    timeframe: str = "5m"
    start_date: str  # YYYY-MM-DD
    end_date: str    # YYYY-MM-DD
    initial_capital: float = 100000.0
    slippage_pct: float = 0.05
    brokerage_per_trade: float = 20.0


class BacktestTradeSchema(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    symbol: str
    side: str
    entry_time: str
    entry_price: float
    exit_time: str
    exit_price: float
    quantity: int
    pnl: float
    charges: float
    exit_reason: str


class EquityPoint(BaseModel):
    timestamp: str
    equity: float
    drawdown_pct: float


class BacktestResultResponse(BaseModel):
    id: str
    job_id: str
    total_return_pct: float
    net_pnl: float
    win_rate_pct: float
    total_trades: int
    winning_trades: int
    losing_trades: int
    max_drawdown_pct: float
    profit_factor: float
    sharpe_ratio: float
    equity_curve: List[EquityPoint]
    trades: List[BacktestTradeSchema]


# ----------------- Paper Trading & Order Schemas -----------------
class MarketTickIngest(BaseModel):
    symbol: str
    price: float
    user_id: Optional[str] = None
    source: str = "INTERNAL_INGESTION_WORKER"


class OrderCreate(BaseModel):
    symbol: str
    instrument_key: Optional[str] = None
    exchange: str = "NSE"
    segment: str = "NSE_EQ"
    product_type: str = Field(default="CNC", pattern="^(CNC|MIS|NRML)$")
    instrument_type: str = "EQ"
    lot_size: int = Field(default=1, ge=1)
    side: str = Field(..., pattern="^(BUY|SELL)$")
    order_type: str = Field(default="MARKET", pattern="^(MARKET|LIMIT|STOP_LOSS)$")
    quantity: int = Field(..., ge=1)
    limit_price: Optional[float] = None
    stop_price: Optional[float] = None
    stop_loss_price: Optional[float] = Field(default=None, gt=0)
    stop_loss_limit_price: Optional[float] = Field(default=None, gt=0)
    stop_loss_execution: str = Field(default="MARKET", pattern="^(MARKET|LIMIT)$")
    target_price: Optional[float] = Field(default=None, gt=0)
    target_execution: str = Field(default="LIMIT", pattern="^(LIMIT|MARKET)$")
    parent_order_id: Optional[str] = None
    order_role: str = Field(default="ENTRY", pattern="^(ENTRY|SL|TP)$")
    idempotency_key: Optional[str] = None


class OrderModifyRequest(BaseModel):
    limit_price: Optional[float] = Field(default=None, gt=0)
    stop_price: Optional[float] = Field(default=None, gt=0)
    quantity: Optional[int] = Field(default=None, ge=1)


class OrderPreviewRequest(BaseModel):
    symbol: str
    instrument_key: Optional[str] = None
    exchange: str = "NSE"
    segment: str = "NSE_EQ"
    product_type: str = Field(default="CNC", pattern="^(CNC|MIS|NRML)$")
    instrument_type: str = "EQ"
    side: str = Field(..., pattern="^(BUY|SELL)$")
    quantity: int = Field(..., ge=1)
    price: float = Field(..., gt=0)
    include_dp_charges: bool = False


class PositionBracketRequest(BaseModel):
    stop_loss_price: Optional[float] = Field(default=None, gt=0)
    stop_loss_limit_price: Optional[float] = Field(default=None, gt=0)
    stop_loss_execution: str = Field(default="MARKET", pattern="^(MARKET|LIMIT)$")
    target_price: Optional[float] = Field(default=None, gt=0)
    target_execution: str = Field(default="LIMIT", pattern="^(LIMIT|MARKET)$")
    clear_stop_loss: bool = False
    clear_target: bool = False


class ReplayPaperOrderRequest(BaseModel):
    session_id: str = Field(..., min_length=1)
    order: OrderCreate


class OrderResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    symbol: str
    instrument_key: Optional[str] = None
    exchange: str = "NSE"
    segment: str = "NSE_EQ"
    product_type: str = "CNC"
    instrument_type: str = "EQ"
    lot_size: int = 1
    side: str
    order_type: str
    quantity: int
    limit_price: Optional[float]
    stop_price: Optional[float]
    stop_loss_price: Optional[float] = None
    target_price: Optional[float] = None
    parent_order_id: Optional[str] = None
    order_role: str = "ENTRY"
    status: str
    filled_quantity: int
    average_price: float
    charges: float
    charge_breakdown: Optional[Dict[str, Any]] = None
    created_at: datetime


class TradeResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    order_id: str
    symbol: str
    instrument_key: Optional[str] = None
    exchange: str = "NSE"
    segment: str = "NSE_EQ"
    product_type: str = "CNC"
    side: str
    quantity: int
    price: float
    charges: float
    charge_breakdown: Optional[Dict[str, Any]] = None
    realized_pnl: float
    executed_at: datetime


class PositionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    symbol: str
    instrument_key: Optional[str] = None
    exchange: str = "NSE"
    segment: str = "NSE_EQ"
    product_type: str = "CNC"
    instrument_type: str = "EQ"
    lot_size: int = 1
    quantity: int
    average_buy_price: float
    margin_blocked: float = 0.0
    current_price: float
    unrealized_pnl: float
    updated_at: datetime


class PortfolioResponse(BaseModel):
    initial_capital: float
    available_cash: float
    invested_amount: float
    total_equity: float
    realized_pnl: float
    unrealized_pnl: float
    net_pnl: float
    positions: List[PositionResponse]


class WalletFundRequest(BaseModel):
    action: str = Field(..., pattern="^(DEPOSIT|WITHDRAW)$")
    amount: float = Field(..., gt=0, le=1000000000.0)
    note: str = Field(default="", max_length=200)


class WalletTransactionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    action: str
    amount: float
    balance_after: float
    note: str
    created_at: datetime


class UserChartStateUpdate(BaseModel):
    instrument_key: str = Field(..., min_length=1, max_length=100)
    timeframe: str = "5m"
    layout_json: Optional[Dict[str, Any]] = None
    drawings_json: Optional[Any] = None


class UserChartStateResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    instrument_key: str
    timeframe: str
    layout_json: Optional[Dict[str, Any]] = None
    drawings_json: Optional[Any] = None
    updated_at: Optional[datetime] = None


# ----------------- Replay Control Schemas -----------------
class ReplayControlRequest(BaseModel):
    action: str = Field(..., pattern="^(start|pause|resume|stop|set_speed|seek|status)$")
    session_id: Optional[str] = None
    symbol: Optional[str] = None
    speed: Optional[float] = 1.0  # 1x..500x
    timeframe: Optional[str] = "1m"
    start_date: Optional[str] = None
    end_date: Optional[str] = None
    start_at: Optional[str] = None
    seek_to: Optional[str] = None
