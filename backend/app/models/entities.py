import uuid
from datetime import datetime, timezone
from sqlalchemy import (
    Column, String, Integer, Float, Boolean, DateTime, ForeignKey, Text, JSON, Enum, UniqueConstraint, Index
)
from sqlalchemy.orm import relationship
from backend.app.database import Base


def generate_uuid() -> str:
    return str(uuid.uuid4())


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class User(Base):
    __tablename__ = "users"

    id = Column(String(36), primary_key=True, default=generate_uuid)
    email = Column(String(255), unique=True, index=True, nullable=False)
    hashed_password = Column(String(255), nullable=False)
    full_name = Column(String(255), nullable=False)
    is_active = Column(Boolean, default=True)
    is_superuser = Column(Boolean, default=False)
    created_at = Column(DateTime, default=utc_now)

    preferences = relationship("UserPreference", back_populates="user", uselist=False, cascade="all, delete-orphan")
    watchlists = relationship("Watchlist", back_populates="user", cascade="all, delete-orphan")
    strategies = relationship("Strategy", back_populates="user", cascade="all, delete-orphan")
    backtest_jobs = relationship("BacktestJob", back_populates="user", cascade="all, delete-orphan")
    orders = relationship("Order", back_populates="user", cascade="all, delete-orphan")
    trades = relationship("Trade", back_populates="user", cascade="all, delete-orphan")
    portfolio = relationship("VirtualPortfolio", back_populates="user", uselist=False, cascade="all, delete-orphan")
    positions = relationship("Position", back_populates="user", cascade="all, delete-orphan")
    wallet_transactions = relationship("WalletTransaction", back_populates="user", cascade="all, delete-orphan")
    chart_states = relationship("UserChartState", back_populates="user", cascade="all, delete-orphan")


class UserPreference(Base):
    __tablename__ = "user_preferences"

    id = Column(String(36), primary_key=True, default=generate_uuid)
    user_id = Column(String(36), ForeignKey("users.id", ondelete="CASCADE"), unique=True, nullable=False)
    default_timeframe = Column(String(10), default="5m")
    theme = Column(String(20), default="dark")
    initial_capital = Column(Float, default=1000000.0)  # Default 10 Lakhs INR
    brokerage_mode = Column(String(30), default="ZERODHA_STANDARD")  # ZERODHA_STANDARD or CUSTOM
    custom_brokerage_flat = Column(Float, default=20.0)
    custom_brokerage_pct = Column(Float, default=0.03)
    custom_delivery_flat = Column(Float, default=0.0)
    custom_delivery_pct = Column(Float, default=0.0)
    custom_options_flat = Column(Float, default=20.0)
    created_at = Column(DateTime, default=utc_now)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)

    user = relationship("User", back_populates="preferences")


class Instrument(Base):
    __tablename__ = "instruments"

    id = Column(String(36), primary_key=True, default=generate_uuid)
    symbol = Column(String(50), unique=True, index=True, nullable=False)
    name = Column(String(255), nullable=False)
    exchange = Column(String(20), default="NSE")
    asset_class = Column(String(20), default="EQUITY")  # EQUITY, INDEX, CRYPTO
    tick_size = Column(Float, default=0.05)
    lot_size = Column(Integer, default=1)
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=utc_now)


class Watchlist(Base):
    __tablename__ = "watchlists"

    id = Column(String(36), primary_key=True, default=generate_uuid)
    user_id = Column(String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    name = Column(String(100), nullable=False)
    created_at = Column(DateTime, default=utc_now)

    user = relationship("User", back_populates="watchlists")
    items = relationship("WatchlistItem", back_populates="watchlist", cascade="all, delete-orphan")


class WatchlistItem(Base):
    __tablename__ = "watchlist_items"

    id = Column(String(36), primary_key=True, default=generate_uuid)
    watchlist_id = Column(String(36), ForeignKey("watchlists.id", ondelete="CASCADE"), nullable=False, index=True)
    symbol = Column(String(50), nullable=False, index=True)
    instrument_key = Column(String(100), nullable=True, index=True)
    exchange = Column(String(20), default="NSE")
    segment = Column(String(20), default="NSE_EQ")
    added_at = Column(DateTime, default=utc_now)

    watchlist = relationship("Watchlist", back_populates="items")


class Strategy(Base):
    __tablename__ = "strategies"

    id = Column(String(36), primary_key=True, default=generate_uuid)
    user_id = Column(String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    name = Column(String(100), nullable=False)
    description = Column(Text, default="")
    instrument = Column(String(50), nullable=False)
    exchange = Column(String(20), default="NSE")
    timeframe = Column(String(10), default="5m")
    
    # Structured Rule Specifications (JSON format, validated by Pydantic)
    entry_conditions = Column(JSON, nullable=False)
    exit_conditions = Column(JSON, nullable=False)
    
    stop_loss_pct = Column(Float, default=1.5)
    target_pct = Column(Float, default=3.0)
    position_size = Column(Integer, default=10)
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=utc_now)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)

    user = relationship("User", back_populates="strategies")
    backtest_jobs = relationship("BacktestJob", back_populates="strategy", cascade="all, delete-orphan")


class BacktestJob(Base):
    __tablename__ = "backtest_jobs"
    __table_args__ = (
        Index("ix_backtests_user_created", "user_id", "created_at"),
    )

    id = Column(String(36), primary_key=True, default=generate_uuid)
    user_id = Column(String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    strategy_id = Column(String(36), ForeignKey("strategies.id", ondelete="SET NULL"), nullable=True)
    symbol = Column(String(50), nullable=False)
    timeframe = Column(String(10), default="5m")
    start_date = Column(String(30), nullable=False)
    end_date = Column(String(30), nullable=False)
    initial_capital = Column(Float, default=100000.0)
    slippage_pct = Column(Float, default=0.05)
    brokerage_per_trade = Column(Float, default=20.0)  # Standard discount broker flat charge
    status = Column(String(20), default="PENDING")  # PENDING, RUNNING, COMPLETED, FAILED
    error_message = Column(Text, nullable=True)
    created_at = Column(DateTime, default=utc_now)

    user = relationship("User", back_populates="backtest_jobs")
    strategy = relationship("Strategy", back_populates="backtest_jobs")
    result = relationship("BacktestResult", back_populates="job", uselist=False, cascade="all, delete-orphan")
    trades = relationship("BacktestTrade", back_populates="job", cascade="all, delete-orphan")


class BacktestResult(Base):
    __tablename__ = "backtest_results"

    id = Column(String(36), primary_key=True, default=generate_uuid)
    job_id = Column(String(36), ForeignKey("backtest_jobs.id", ondelete="CASCADE"), unique=True, nullable=False)
    total_return_pct = Column(Float, default=0.0)
    net_pnl = Column(Float, default=0.0)
    win_rate_pct = Column(Float, default=0.0)
    total_trades = Column(Integer, default=0)
    winning_trades = Column(Integer, default=0)
    losing_trades = Column(Integer, default=0)
    max_drawdown_pct = Column(Float, default=0.0)
    profit_factor = Column(Float, default=0.0)
    sharpe_ratio = Column(Float, default=0.0)
    equity_curve = Column(JSON, default=list)  # list of {timestamp, equity, drawdown}
    created_at = Column(DateTime, default=utc_now)

    job = relationship("BacktestJob", back_populates="result")


class BacktestTrade(Base):
    __tablename__ = "backtest_trades"

    id = Column(String(36), primary_key=True, default=generate_uuid)
    job_id = Column(String(36), ForeignKey("backtest_jobs.id", ondelete="CASCADE"), nullable=False, index=True)
    symbol = Column(String(50), nullable=False)
    side = Column(String(10), nullable=False)  # BUY / SELL
    entry_time = Column(String(30), nullable=False)
    entry_price = Column(Float, nullable=False)
    exit_time = Column(String(30), nullable=False)
    exit_price = Column(Float, nullable=False)
    quantity = Column(Integer, nullable=False)
    pnl = Column(Float, nullable=False)
    charges = Column(Float, default=0.0)
    exit_reason = Column(String(50), default="TARGET")  # TARGET, STOP_LOSS, SIGNAL, END_OF_SESSION

    job = relationship("BacktestJob", back_populates="trades")


class Order(Base):
    __tablename__ = "orders"
    __table_args__ = (
        UniqueConstraint("user_id", "idempotency_key", name="uq_user_order_idempotency"),
        Index("ix_orders_user_status", "user_id", "status"),
        Index("ix_orders_user_created", "user_id", "created_at"),
    )

    id = Column(String(36), primary_key=True, default=generate_uuid)
    user_id = Column(String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    symbol = Column(String(50), nullable=False, index=True)
    instrument_key = Column(String(100), nullable=True, index=True)
    exchange = Column(String(20), default="NSE")
    segment = Column(String(20), default="NSE_EQ")
    product_type = Column(String(15), default="CNC")  # CNC, MIS, NRML
    instrument_type = Column(String(20), default="EQ")  # EQ, FUT, CE, PE, INDEX, COMMODITY
    lot_size = Column(Integer, default=1)
    side = Column(String(10), nullable=False)  # BUY / SELL
    order_type = Column(String(20), default="MARKET")  # MARKET, LIMIT, STOP_LOSS
    quantity = Column(Integer, nullable=False)
    limit_price = Column(Float, nullable=True)
    stop_price = Column(Float, nullable=True)
    stop_loss_price = Column(Float, nullable=True)
    target_price = Column(Float, nullable=True)
    parent_order_id = Column(String(36), nullable=True, index=True)
    order_role = Column(String(15), default="ENTRY")  # ENTRY, SL, TP
    status = Column(String(20), default="PENDING")  # PENDING, FILLED, REJECTED, CANCELLED
    filled_quantity = Column(Integer, default=0)
    average_price = Column(Float, default=0.0)
    charges = Column(Float, default=0.0)
    charge_breakdown = Column(JSON, nullable=True)
    idempotency_key = Column(String(64), nullable=True, index=True)
    created_at = Column(DateTime, default=utc_now)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)

    user = relationship("User", back_populates="orders")
    trades = relationship("Trade", back_populates="order", cascade="all, delete-orphan")


class Trade(Base):
    __tablename__ = "trades"
    __table_args__ = (
        UniqueConstraint("order_id", name="uq_trade_order"),
        Index("ix_trades_user_executed", "user_id", "executed_at"),
    )

    id = Column(String(36), primary_key=True, default=generate_uuid)
    user_id = Column(String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    order_id = Column(String(36), ForeignKey("orders.id", ondelete="CASCADE"), nullable=False)
    symbol = Column(String(50), nullable=False)
    instrument_key = Column(String(100), nullable=True, index=True)
    exchange = Column(String(20), default="NSE")
    segment = Column(String(20), default="NSE_EQ")
    product_type = Column(String(15), default="CNC")
    side = Column(String(10), nullable=False)
    quantity = Column(Integer, nullable=False)
    price = Column(Float, nullable=False)
    charges = Column(Float, default=0.0)
    charge_breakdown = Column(JSON, nullable=True)
    realized_pnl = Column(Float, default=0.0)
    executed_at = Column(DateTime, default=utc_now)

    user = relationship("User", back_populates="trades")
    order = relationship("Order", back_populates="trades")


class VirtualPortfolio(Base):
    __tablename__ = "virtual_portfolios"

    id = Column(String(36), primary_key=True, default=generate_uuid)
    user_id = Column(String(36), ForeignKey("users.id", ondelete="CASCADE"), unique=True, nullable=False)
    initial_capital = Column(Float, default=1000000.0)
    available_cash = Column(Float, default=1000000.0)
    invested_amount = Column(Float, default=0.0)
    realized_pnl = Column(Float, default=0.0)
    unrealized_pnl = Column(Float, default=0.0)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)

    user = relationship("User", back_populates="portfolio")


class Position(Base):
    __tablename__ = "positions"
    __table_args__ = (
        Index("ix_positions_user_symbol", "user_id", "symbol"),
    )

    id = Column(String(36), primary_key=True, default=generate_uuid)
    user_id = Column(String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    symbol = Column(String(50), nullable=False, index=True)
    instrument_key = Column(String(100), nullable=True, index=True)
    exchange = Column(String(20), default="NSE")
    segment = Column(String(20), default="NSE_EQ")
    product_type = Column(String(15), default="CNC")
    instrument_type = Column(String(20), default="EQ")
    lot_size = Column(Integer, default=1)
    quantity = Column(Integer, default=0)  # positive = long, negative = short
    average_buy_price = Column(Float, default=0.0)
    margin_blocked = Column(Float, default=0.0)
    current_price = Column(Float, default=0.0)
    unrealized_pnl = Column(Float, default=0.0)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)

    user = relationship("User", back_populates="positions")


class WalletTransaction(Base):
    __tablename__ = "wallet_transactions"

    id = Column(String(36), primary_key=True, default=generate_uuid)
    user_id = Column(String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    action = Column(String(20), nullable=False)  # DEPOSIT, WITHDRAW, RESET
    amount = Column(Float, nullable=False)
    balance_after = Column(Float, nullable=False)
    note = Column(String(255), default="")
    created_at = Column(DateTime, default=utc_now)

    user = relationship("User", back_populates="wallet_transactions")


class UserChartState(Base):
    __tablename__ = "user_chart_states"
    __table_args__ = (
        UniqueConstraint("user_id", "instrument_key", name="uq_user_chart_instrument"),
    )

    id = Column(String(36), primary_key=True, default=generate_uuid)
    user_id = Column(String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    instrument_key = Column(String(100), nullable=False, index=True)
    timeframe = Column(String(10), default="5m")
    layout_json = Column(JSON, nullable=True)
    drawings_json = Column(JSON, nullable=True)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)

    user = relationship("User", back_populates="chart_states")


class AuditLog(Base):
    __tablename__ = "audit_logs"
    __table_args__ = (
        Index("ix_audit_logs_user_created", "user_id", "created_at"),
    )

    id = Column(String(36), primary_key=True, default=generate_uuid)
    user_id = Column(String(36), nullable=False, index=True)
    action = Column(String(100), nullable=False)
    details = Column(JSON, nullable=True)
    ip_address = Column(String(50), nullable=True)
    created_at = Column(DateTime, default=utc_now)
