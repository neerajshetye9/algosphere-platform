import pytest
from backend.app.indicators.sma import calculate_sma
from backend.app.indicators.ema import calculate_ema
from backend.app.indicators.rsi import calculate_rsi
from backend.app.indicators.macd import calculate_macd
from backend.app.indicators.vwap import calculate_vwap
from backend.app.indicators.bollinger import calculate_bollinger_bands
from backend.app.indicators.atr import calculate_atr

def test_sma():
    prices = [10.0, 20.0, 30.0, 40.0, 50.0]
    sma = calculate_sma(prices, period=3)
    assert sma[0] is None
    assert sma[1] is None
    assert sma[2] == 20.0  # (10+20+30)/3
    assert sma[3] == 30.0  # (20+30+40)/3
    assert sma[4] == 40.0  # (30+40+50)/3

def test_ema():
    prices = [10.0, 11.0, 12.0, 13.0, 14.0, 15.0]
    ema = calculate_ema(prices, period=3)
    assert ema[0] is None
    assert ema[1] is None
    assert ema[2] == 11.0  # initial SMA = (10+11+12)/3 = 11.0
    # mult = 2 / (3+1) = 0.5
    # next = (13 - 11)*0.5 + 11 = 12.0
    assert ema[3] == 12.0

def test_rsi():
    # 20 steadily increasing prices should yield RSI close to 100
    prices = [float(100 + i) for i in range(25)]
    rsi = calculate_rsi(prices, period=14)
    assert rsi[13] is None
    assert rsi[14] == 100.0
    assert rsi[-1] == 100.0

def test_macd():
    prices = [float(100 + (i % 5)) for i in range(50)]
    macd = calculate_macd(prices, fast_period=12, slow_period=26, signal_period=9)
    assert "macd_line" in macd
    assert "signal_line" in macd
    assert "histogram" in macd
    assert len(macd["macd_line"]) == 50

def test_vwap():
    highs = [105.0, 106.0, 104.0]
    lows = [95.0, 96.0, 94.0]
    closes = [100.0, 102.0, 99.0]
    volumes = [100.0, 200.0, 100.0]
    vwap = calculate_vwap(highs, lows, closes, volumes)
    assert len(vwap) == 3
    assert vwap[0] == 100.0

def test_bollinger_bands():
    prices = [10.0] * 30
    bb = calculate_bollinger_bands(prices, period=20, num_std=2.0)
    assert bb["middle"][19] == 10.0
    assert bb["upper"][19] == 10.0
    assert bb["lower"][19] == 10.0

def test_atr():
    highs = [110.0] * 20
    lows = [90.0] * 20
    closes = [100.0] * 20
    atr = calculate_atr(highs, lows, closes, period=14)
    assert atr[13] == 20.0
