from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import declarative_base, sessionmaker
from backend.app.config import settings

connect_args = {}
if settings.DATABASE_URL.startswith("sqlite"):
    connect_args = {"check_same_thread": False}

engine = create_engine(
    settings.DATABASE_URL,
    connect_args=connect_args,
    pool_pre_ping=True
)

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()


def ensure_schema_updates(target_engine=None) -> None:
    """Safely adds newly introduced columns to existing pre-populated dev SQLite/SQL tables."""
    eng = target_engine or engine
    inspector = inspect(eng)
    expected_columns = {
        "users": {
            "is_superuser": "BOOLEAN DEFAULT FALSE",
        },
        "user_preferences": {
            "brokerage_mode": "VARCHAR(30) DEFAULT 'ZERODHA_STANDARD'",
            "custom_brokerage_flat": "FLOAT DEFAULT 20.0",
            "custom_brokerage_pct": "FLOAT DEFAULT 0.03",
            "custom_delivery_flat": "FLOAT DEFAULT 0.0",
            "custom_delivery_pct": "FLOAT DEFAULT 0.0",
            "custom_options_flat": "FLOAT DEFAULT 20.0",
        },
        "watchlist_items": {
            "instrument_key": "VARCHAR(100)",
            "exchange": "VARCHAR(20) DEFAULT 'NSE'",
            "segment": "VARCHAR(20) DEFAULT 'NSE_EQ'",
        },
        "orders": {
            "instrument_key": "VARCHAR(100)",
            "exchange": "VARCHAR(20) DEFAULT 'NSE'",
            "segment": "VARCHAR(20) DEFAULT 'NSE_EQ'",
            "product_type": "VARCHAR(15) DEFAULT 'CNC'",
            "instrument_type": "VARCHAR(20) DEFAULT 'EQ'",
            "lot_size": "INTEGER DEFAULT 1",
            "stop_loss_price": "FLOAT",
            "target_price": "FLOAT",
            "parent_order_id": "VARCHAR(36)",
            "order_role": "VARCHAR(15) DEFAULT 'ENTRY'",
            "charge_breakdown": "JSON",
        },
        "trades": {
            "instrument_key": "VARCHAR(100)",
            "exchange": "VARCHAR(20) DEFAULT 'NSE'",
            "segment": "VARCHAR(20) DEFAULT 'NSE_EQ'",
            "product_type": "VARCHAR(15) DEFAULT 'CNC'",
            "charge_breakdown": "JSON",
        },
        "positions": {
            "instrument_key": "VARCHAR(100)",
            "exchange": "VARCHAR(20) DEFAULT 'NSE'",
            "segment": "VARCHAR(20) DEFAULT 'NSE_EQ'",
            "product_type": "VARCHAR(15) DEFAULT 'CNC'",
            "instrument_type": "VARCHAR(20) DEFAULT 'EQ'",
            "lot_size": "INTEGER DEFAULT 1",
            "margin_blocked": "FLOAT DEFAULT 0.0",
        },
    }

    with eng.begin() as conn:
        existing_tables = set(inspector.get_table_names())
        for table_name, cols in expected_columns.items():
            if table_name not in existing_tables:
                continue
            existing_cols = {c["name"] for c in inspector.get_columns(table_name)}
            for col_name, col_def in cols.items():
                if col_name not in existing_cols:
                    conn.execute(text(f"ALTER TABLE {table_name} ADD COLUMN {col_name} {col_def}"))


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
