import os
from datetime import datetime, timedelta
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

# Set fixed seed for deterministic, realistic data generation
np.random.seed(42)

SYMBOLS_CONFIG = {
    "NIFTY50": {"base_price": 24200.0, "daily_vol": 0.008, "exchange": "NSE", "asset": "INDEX"},
    "BANKNIFTY": {"base_price": 51500.0, "daily_vol": 0.012, "exchange": "NSE", "asset": "INDEX"},
    "RELIANCE": {"base_price": 2980.0, "daily_vol": 0.014, "exchange": "NSE", "asset": "EQUITY"},
    "TCS": {"base_price": 4120.0, "daily_vol": 0.011, "exchange": "NSE", "asset": "EQUITY"},
    "INFY": {"base_price": 1840.0, "daily_vol": 0.015, "exchange": "NSE", "asset": "EQUITY"},
    "HDFCBANK": {"base_price": 1690.0, "daily_vol": 0.010, "exchange": "NSE", "asset": "EQUITY"},
    "AAPL": {"base_price": 228.0, "daily_vol": 0.013, "exchange": "NASDAQ", "asset": "EQUITY"},
    "TSLA": {"base_price": 245.0, "daily_vol": 0.025, "exchange": "NASDAQ", "asset": "EQUITY"},
}

def generate_session_candles(symbol: str, base_price: float, daily_vol: float, days: int = 30):
    start_date = datetime(2026, 10, 1, 9, 15, 0)
    current_price = base_price
    
    records = []
    minute_vol = daily_vol / np.sqrt(375)  # 375 minutes in trading session
    
    current_day = start_date
    days_generated = 0
    
    while days_generated < days:
        # Skip weekends (5: Saturday, 6: Sunday)
        if current_day.weekday() >= 5:
            current_day += timedelta(days=1)
            continue
            
        session_time = current_day.replace(hour=9, minute=15, second=0)
        
        # Realistic session trend
        session_drift = np.random.normal(0, daily_vol * 0.3)
        
        for m in range(375):
            candle_time = session_time + timedelta(minutes=m)
            open_p = current_price
            
            # Minute returns with occasional micro-trends
            ret = np.random.normal(session_drift / 375, minute_vol)
            close_p = open_p * (1.0 + ret)
            
            # Generate high/low wick
            wick_spread = abs(close_p - open_p) + (open_p * np.random.exponential(minute_vol * 0.5))
            high_p = max(open_p, close_p) + (wick_spread * np.random.uniform(0.1, 0.6))
            low_p = min(open_p, close_p) - (wick_spread * np.random.uniform(0.1, 0.6))
            
            # Ensure proper rounding
            open_p = round(open_p, 2)
            high_p = round(max(high_p, open_p, close_p), 2)
            low_p = round(min(low_p, open_p, close_p), 2)
            close_p = round(close_p, 2)
            
            # Volume with intraday U-shape (higher at open and close)
            u_curve = 1.0 + 2.0 * ((m - 187.5) / 187.5) ** 2
            base_vol = 5000 if base_price > 1000 else 25000
            volume = int(np.random.poisson(base_vol) * u_curve)
            oi = int(np.random.uniform(100000, 500000)) if "NIFTY" in symbol else 0
            
            records.append({
                "ticker": symbol,
                "date": candle_time.strftime("%Y-%m-%d"),
                "time": candle_time.strftime("%H:%M:%S"),
                "datetime": candle_time.strftime("%Y-%m-%d %H:%M:%S"),
                "open": open_p,
                "high": high_p,
                "low": low_p,
                "close": close_p,
                "volume": volume,
                "open_interest": oi
            })
            current_price = close_p
            
        days_generated += 1
        current_day += timedelta(days=1)
        
    return records

def main():
    output_dir = os.path.join(os.path.dirname(__file__), "sample_data")
    os.makedirs(output_dir, exist_ok=True)
    
    print(f"Generating realistic Parquet historical data in: {output_dir}")
    for symbol, cfg in SYMBOLS_CONFIG.items():
        candles = generate_session_candles(symbol, cfg["base_price"], cfg["daily_vol"], days=20)
        
        # Convert to PyArrow Table with explicit synthetic data labeling metadata
        table = pa.Table.from_pylist(candles)
        existing_meta = table.schema.metadata or {}
        synthetic_meta = {
            **existing_meta,
            b"is_synthetic": b"true",
            b"generator": b"algosphere-sample-pipeline",
            b"notice": b"Simulated research data only. Not real financial advice or real market tick data."
        }
        table = table.replace_schema_metadata(synthetic_meta)
        filepath = os.path.join(output_dir, f"{symbol}_1m.parquet")
        pq.write_table(table, filepath, compression="snappy")
        print(f"  ✓ Created {filepath} ({len(candles):,} 1m candles)")

if __name__ == "__main__":
    main()
