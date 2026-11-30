'use client';

import React, { useState, useEffect } from 'react';
import { 
  Search, Plus, ArrowUpRight, ArrowDownRight, RefreshCw, 
  TrendingUp, ShieldAlert, BarChart2, Layers, DollarSign 
} from 'lucide-react';
import TradingChart from '@/components/TradingChart';
import ReplayControls from '@/components/ReplayControls';
import OrderModal from '@/components/OrderModal';
import { api, getAuthToken } from '@/lib/api';
import { marketWS } from '@/lib/websocket';

export default function DashboardPage() {
  const [instruments, setInstruments] = useState<any[]>([]);
  const [selectedSymbol, setSelectedSymbol] = useState<string>('NIFTY50');
  const [timeframe, setTimeframe] = useState<string>('5m');
  const [chartRange, setChartRange] = useState<'recent' | '2024' | '2025' | '2026' | 'all' | 'custom'>('recent');
  const [startDate, setStartDate] = useState('2024-01-01');
  const [endDate, setEndDate] = useState('2026-10-23');
  const [customStart, setCustomStart] = useState('2024-01-01');
  const [customEnd, setCustomEnd] = useState('2026-10-23');
  const [overlays, setOverlays] = useState<string[]>(['EMA 9', 'EMA 21']);
  const [candles, setCandles] = useState<any[]>([]);
  const [quotes, setQuotes] = useState<Record<string, any>>({});
  const [portfolio, setPortfolio] = useState<any>(null);
  const [orders, setOrders] = useState<any[]>([]);
  const [trades, setTrades] = useState<any[]>([]);
  const [activeTab, setActiveTab] = useState<'POSITIONS' | 'ORDERS' | 'TRADES'>('POSITIONS');
  const [isOrderModalOpen, setIsOrderModalOpen] = useState(false);
  const [orderModalSide, setOrderModalSide] = useState<'BUY' | 'SELL'>('BUY');
  const [loadingChart, setLoadingChart] = useState(false);
  const [chartError, setChartError] = useState<string | null>(null);
  const [searchQuery, setSearchQuery] = useState('');

  // 1. Initial Data Fetch
  useEffect(() => {
    // Fetch tradeable instruments
    api.getInstruments()
      .then((data) => {
        setInstruments(data);
      })
      .catch((e) => console.error(e));

    // Fetch initial market quotes
    api.getQuotes()
      .then((data) => {
        const qMap: Record<string, any> = {};
        data.forEach((q) => (qMap[q.symbol] = q));
        setQuotes(qMap);
      })
      .catch((e) => console.error(e));

    // Fetch portfolio and recent orders
    refreshUserData();

    // Connect WebSocket
    marketWS.connect();
    const unsub = marketWS.onMessage((msg) => {
      if (msg.type === 'QUOTE_UPDATE' && msg.data) {
        const q = msg.data;
        setQuotes((prev) => ({ ...prev, [q.symbol]: q }));

        // If update matches active chart symbol, append/update candle
        if (q.symbol === selectedSymbol) {
          setCandles((prevCandles) => {
            if (!prevCandles.length) return prevCandles;
            const updated = [...prevCandles];
            const last = updated[updated.length - 1];
            // Update last candle close, high, low
            updated[updated.length - 1] = {
              ...last,
              close: q.last_price,
              high: Math.max(last.high, q.last_price),
              low: Math.min(last.low, q.last_price),
            };
            return updated;
          });
        }
      }
    });

    return () => unsub();
  }, [selectedSymbol]);

  // 2. Fetch Candles on symbol or timeframe change
  useEffect(() => {
    setLoadingChart(true);
    setChartError(null);
    let active = true;
    const windows: Record<string, [string, string]> = {
      '2024': ['2024-01-01', '2024-12-31'],
      '2025': ['2025-01-01', '2025-12-31'],
      '2026': ['2026-01-01', '2026-10-23'],
      all: ['2024-01-01', '2026-10-23'],
    };
    const window = chartRange === 'custom' ? [startDate, endDate] as [string, string] : windows[chartRange];
    const limit = chartRange === 'recent' ? 300 : chartRange === 'all' ? 300000 : 100000;
    api.getCandles(selectedSymbol, timeframe, window?.[0], window?.[1], limit)
      .then((data) => {
        if (active) setCandles(data);
      })
      .catch((e) => {
        if (active) {
          setCandles([]);
          setChartError(e.message || 'Could not load market data.');
        }
      })
      .finally(() => { if (active) setLoadingChart(false); });
    return () => { active = false; };
  }, [selectedSymbol, timeframe, chartRange, startDate, endDate]);

  const chooseRange = (range: 'recent' | '2024' | '2025' | '2026' | 'all') => {
    setChartRange(range);
    if (range === '2024') { setStartDate('2024-01-01'); setEndDate('2024-12-31'); }
    if (range === '2025') { setStartDate('2025-01-01'); setEndDate('2025-12-31'); }
    if (range === '2026') { setStartDate('2026-01-01'); setEndDate('2026-10-23'); }
    if (range === 'all') { setStartDate('2024-01-01'); setEndDate('2026-10-23'); }
  };

  const applyCustomRange = () => {
    if (!customStart || !customEnd || customStart > customEnd) {
      setChartError('Choose a valid date range where the start is before the end.');
      return;
    }
    setStartDate(customStart);
    setEndDate(customEnd);
    setChartRange('custom');
  };

  const refreshUserData = () => {
    if (getAuthToken()) {
      api.getPortfolio().then(setPortfolio).catch(() => {});
      api.getOrders().then(setOrders).catch(() => {});
      api.getTrades().then(setTrades).catch(() => {});
    }
  };

  const currentQuote = quotes[selectedSymbol] || {
    last_price: candles[candles.length - 1]?.close || 0,
    change: 0,
    change_pct: 0,
  };

  const filteredInstruments = instruments.filter(
    (i) =>
      i.symbol.toLowerCase().includes(searchQuery.toLowerCase()) ||
      i.name.toLowerCase().includes(searchQuery.toLowerCase())
  );

  return (
    <div className="mx-auto w-full max-w-[1680px] space-y-4 px-3 py-4 sm:px-5 lg:px-7">
      <div className="flex flex-wrap items-end justify-between gap-3 border-b border-[#252d3b] pb-4">
        <div>
          <div className="mb-1 flex items-center gap-2 text-[10px] font-bold uppercase tracking-[0.2em] text-blue-400"><span className="h-1.5 w-1.5 rounded-full bg-emerald-400" /> Research terminal</div>
          <h1 className="text-xl font-semibold tracking-tight text-white sm:text-2xl">Markets <span className="text-gray-500">/</span> {selectedSymbol}</h1>
          <p className="mt-1 text-xs text-gray-500">Historical analysis · Indian exchange time · paper execution only</p>
        </div>
        <div className="flex items-center gap-5 rounded-lg border border-[#252d3b] bg-[#11151d] px-4 py-2.5">
          <div><div className="text-[9px] font-semibold uppercase tracking-wider text-gray-500">Virtual buying power</div><div className="mt-0.5 font-mono text-sm font-semibold text-emerald-400">₹{Number(portfolio?.available_cash ?? 1000000).toLocaleString('en-IN', { maximumFractionDigits: 0 })}</div></div>
          <div className="h-8 w-px bg-[#252d3b]" />
          <div><div className="text-[9px] font-semibold uppercase tracking-wider text-gray-500">Session</div><div className="mt-0.5 flex items-center gap-1.5 text-xs font-medium text-gray-200"><span className="h-1.5 w-1.5 rounded-full bg-amber-400" /> Historical</div></div>
        </div>
      </div>
      
      {/* Top Ticker Bar */}
      <div className="flex gap-2 overflow-x-auto pb-1 [scrollbar-width:thin]">
        {instruments.slice(0, 8).map((inst) => {
          const q = quotes[inst.symbol];
          const isSelected = inst.symbol === selectedSymbol;
          const isPositive = (q?.change || 0) >= 0;
          return (
            <button
              key={inst.symbol}
              onClick={() => setSelectedSymbol(inst.symbol)}
              className={`min-w-[142px] flex-1 rounded-lg border px-3 py-2 text-left transition ${
                isSelected
                  ? 'bg-blue-600/15 border-blue-500/50 shadow-md'
                  : 'bg-[#151922] border-[#2A3040] hover:bg-[#1E2430]'
              }`}
            >
              <div className="flex justify-between items-center text-[10px] text-gray-400 font-semibold">
                <span>{inst.symbol}</span>
                <span className="font-mono text-[9px] text-gray-500">{inst.exchange}</span>
              </div>
              <div className="text-xs font-mono font-bold text-white mt-0.5">
                ₹{q?.last_price?.toFixed(2) || '---'}
              </div>
              <div
                className={`flex items-center text-[10px] font-mono mt-0.5 ${
                  isPositive ? 'text-emerald-400' : 'text-rose-400'
                }`}
              >
                {isPositive ? <ArrowUpRight className="w-3 h-3" /> : <ArrowDownRight className="w-3 h-3" />}
                <span>
                  {isPositive ? '+' : ''}
                  {q?.change_pct?.toFixed(2) || '0.00'}%
                </span>
              </div>
            </button>
          );
        })}
      </div>

      {/* Main Terminal Grid */}
      <div className="grid min-w-0 grid-cols-1 gap-3 lg:grid-cols-[250px_minmax(0,1fr)]">
        
        {/* Left Column: Watchlist & Search (Desktop 1 col, Mobile full) */}
        <div className="flex h-[330px] flex-col rounded-lg border border-[#252d3b] bg-[#11151d] p-3 lg:sticky lg:top-[76px] lg:h-[calc(100vh-96px)] lg:min-h-[560px]">
          <div className="flex items-center space-x-2 pb-2 border-b border-[#2A3040]">
            <Search className="w-4 h-4 text-gray-400" />
            <input
              type="text"
              placeholder="Search symbol..."
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              className="w-full bg-transparent text-xs text-white placeholder-gray-500 focus:outline-none"
            />
          </div>

          <div className="flex-1 overflow-y-auto divide-y divide-[#1E2430] mt-2">
            {filteredInstruments.map((inst) => {
              const q = quotes[inst.symbol];
              const isSelected = inst.symbol === selectedSymbol;
              const isPositive = (q?.change || 0) >= 0;
              return (
                <button
                  key={inst.symbol}
                  type="button" onClick={() => setSelectedSymbol(inst.symbol)}
                  className={`w-full py-2.5 px-2 flex items-center justify-between rounded-md text-left transition ${
                    isSelected ? 'bg-blue-600/20' : 'hover:bg-[#1E2430]'
                  }`}
                >
                  <div>
                    <div className="text-xs font-bold text-white">{inst.symbol}</div>
                    <div className="text-[10px] text-gray-400 truncate max-w-[120px]">{inst.name}</div>
                  </div>
                  <div className="text-right">
                    <div className="text-xs font-mono font-bold text-white">
                      ₹{q?.last_price?.toFixed(2) || '---'}
                    </div>
                    <div
                      className={`text-[10px] font-mono ${
                        isPositive ? 'text-emerald-400' : 'text-rose-400'
                      }`}
                    >
                      {isPositive ? '+' : ''}
                      {q?.change_pct?.toFixed(2) || '0.00'}%
                    </div>
                  </div>
                </button>
              );
            })}
          </div>

          {/* Quick Stats Box */}
          <div className="pt-2 border-t border-[#2A3040] text-[11px] font-mono space-y-1">
            <div className="flex justify-between text-gray-400">
              <span>Active Instrument:</span>
              <span className="text-white font-bold">{selectedSymbol}</span>
            </div>
            <div className="flex justify-between text-gray-400">
              <span>Virtual Cash:</span>
              <span className="text-emerald-400">
                ₹{portfolio?.available_cash ? Number(portfolio.available_cash).toLocaleString('en-IN') : '10,00,000'}
              </span>
            </div>
          </div>
        </div>

        {/* Right Column: Chart, Replay Bar, Order Triggers */}
        <div className="min-w-0 space-y-3">
          
          {/* Controls Header: Timeframe + Buy/Sell Triggers */}
          <div className="flex flex-col items-stretch justify-between gap-3 rounded-lg border border-[#252d3b] bg-[#11151d] p-3 xl:flex-row xl:items-center">
            
            {/* Timeframe selector */}
            <div className="flex min-w-0 items-center gap-1 overflow-x-auto pb-1 [scrollbar-width:thin] xl:pb-0">
              {(['1m', '2m', '3m', '5m', '10m', '15m', '30m', '45m', '1h', '4h', '1d', '1w', '1mo', '1y'] as const).map((tf) => (
                <button
                  key={tf}
                  onClick={() => setTimeframe(tf)}
                  className={`shrink-0 rounded-md px-2.5 py-1.5 text-xs font-mono font-semibold transition ${
                    timeframe === tf
                      ? 'bg-blue-600 text-white'
                      : 'bg-[#1E2430] text-gray-400 hover:text-white'
                  }`}
                >
                  {tf}
                </button>
              ))}
            </div>

            {/* Quick Paper Trade Trigger Buttons */}
            <div className="flex items-center gap-2">
              <button
                onClick={() => {
                  setOrderModalSide('BUY');
                  setIsOrderModalOpen(true);
                }}
                className="flex items-center gap-1.5 rounded-md bg-emerald-600 px-4 py-2 text-xs font-bold text-white transition hover:bg-emerald-500"
              >
                <span>BUY</span>
                <span className="font-mono text-[10px] opacity-80">₹{currentQuote.last_price?.toFixed(2)}</span>
              </button>
              <button
                onClick={() => {
                  setOrderModalSide('SELL');
                  setIsOrderModalOpen(true);
                }}
                className="flex items-center gap-1.5 rounded-md bg-rose-600 px-4 py-2 text-xs font-bold text-white transition hover:bg-rose-500"
              >
                <span>SELL</span>
                <span className="font-mono text-[10px] opacity-80">₹{currentQuote.last_price?.toFixed(2)}</span>
              </button>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-x-4 gap-y-2 rounded-lg border border-[#252d3b] bg-[#11151d] px-3 py-2.5 text-[11px]">
            <span className="mr-1 font-semibold uppercase tracking-wide text-gray-400">Overlays</span>
            {['EMA 9', 'EMA 21', 'SMA 20', 'VWAP'].map((overlay) => (
              <label key={overlay} title={overlay === 'VWAP' && !candles.some((c) => c.volume > 0) ? 'VWAP requires volume, which is not present in NIFTY spot point data.' : undefined} className={`flex items-center gap-1.5 ${overlay === 'VWAP' && !candles.some((c) => c.volume > 0) ? 'cursor-not-allowed text-gray-600' : 'cursor-pointer text-gray-300'}`}>
                <input type="checkbox" disabled={overlay === 'VWAP' && !candles.some((c) => c.volume > 0)} checked={overlays.includes(overlay)} onChange={(e) => setOverlays((prev) => e.target.checked ? [...prev, overlay] : prev.filter((x) => x !== overlay))} className="accent-blue-500" />
                {overlay}
              </label>
            ))}
            <span className="ml-auto hidden text-gray-500 sm:inline">Studies are calculated on the selected bars</span>
          </div>

          <div className="flex flex-wrap items-center gap-2 rounded-lg border border-[#252d3b] bg-[#11151d] px-3 py-2.5">
            <span className="mr-1 text-[10px] font-bold uppercase tracking-wider text-gray-500">History</span>
            {([
              ['recent', 'Recent'], ['2024', '2024'], ['2025', '2025'], ['2026', '2026'], ['all', 'All data'],
            ] as const).map(([key, label]) => (
              <button key={key} type="button" onClick={() => chooseRange(key)} className={`rounded-md px-2.5 py-1.5 text-[11px] font-semibold transition ${chartRange === key ? 'bg-blue-600/20 text-blue-300 ring-1 ring-blue-500/30' : 'text-gray-400 hover:bg-[#202938] hover:text-gray-100'}`}>{label}</button>
            ))}
            <div className="ml-auto flex flex-wrap items-center gap-2 border-l border-[#252d3b] pl-2">
              <input aria-label="Start date" type="date" min="2024-01-01" max="2026-10-23" value={customStart} onChange={(e) => setCustomStart(e.target.value)} className="rounded border border-[#303a4c] bg-[#0b0e14] px-2 py-1.5 text-[10px] text-gray-300" />
              <span className="text-gray-600">to</span>
              <input aria-label="End date" type="date" min="2024-01-01" max="2026-10-23" value={customEnd} onChange={(e) => setCustomEnd(e.target.value)} className="rounded border border-[#303a4c] bg-[#0b0e14] px-2 py-1.5 text-[10px] text-gray-300" />
              <button type="button" onClick={applyCustomRange} className="rounded-md bg-[#273246] px-3 py-1.5 text-[10px] font-semibold text-gray-200 hover:bg-[#34435d]">Load range</button>
            </div>
            <span className="basis-full text-[10px] text-gray-600">NIFTY spot coverage: Jan 2024 – Oct 23, 2026 · timestamps shown in IST</span>
          </div>

          {/* Interactive TradingView Chart */}
          <div className="h-[480px] min-w-0 sm:h-[560px] xl:h-[calc(100vh-290px)] xl:min-h-[560px]">
            {loadingChart ? (
              <div className="flex h-full w-full items-center justify-center rounded-lg border border-[#252d3b] bg-[#0b0e14] text-xs text-gray-400">
                <RefreshCw className="w-5 h-5 animate-spin mr-2 text-blue-500" />
                Loading Parquet candlestick dataset...
              </div>
            ) : chartError ? (
              <div className="flex h-full flex-col items-center justify-center rounded-lg border border-[#252d3b] bg-[#0b0e14] px-6 text-center">
                <BarChart2 className="mb-3 h-8 w-8 text-gray-600" />
                <div className="text-sm font-semibold text-gray-200">Market data unavailable</div>
                <p className="mt-1 max-w-md text-xs leading-5 text-gray-500">{chartError}</p>
                {!getAuthToken() && <a href="/login" className="mt-4 rounded-md bg-blue-600 px-4 py-2 text-xs font-semibold text-white hover:bg-blue-500">Sign in to load NIFTY data</a>}
              </div>
            ) : candles.length === 0 ? (
              <div className="flex h-full flex-col items-center justify-center rounded-lg border border-[#252d3b] bg-[#0b0e14] text-center">
                <BarChart2 className="mb-3 h-8 w-8 text-gray-600" /><div className="text-sm font-semibold text-gray-200">No candles in this range</div><p className="mt-1 text-xs text-gray-500">Choose another symbol or timeframe.</p>
              </div>
            ) : (
              <TradingChart
                candles={candles}
                symbol={selectedSymbol}
                timeframe={timeframe}
                overlays={overlays}
              />
            )}
          </div>

          {/* Market Replay Controls Bar */}
          <ReplayControls
            currentSymbol={selectedSymbol}
            timeframe={timeframe}
          />

        </div>
      </div>

      {/* Bottom Terminal Tabs: Positions, Orders, Trade History */}
      <div className="overflow-hidden rounded-lg border border-[#252d3b] bg-[#11151d]">
        <div className="flex border-b border-[#2A3040] bg-[#0B0E14] text-xs">
          {(['POSITIONS', 'ORDERS', 'TRADES'] as const).map((tab) => (
            <button
              key={tab}
              onClick={() => setActiveTab(tab)}
              className={`px-4 py-2.5 font-bold transition ${
                activeTab === tab
                  ? 'border-b-2 border-blue-500 text-blue-400 bg-[#151922]'
                  : 'text-gray-400 hover:text-white'
              }`}
            >
              {tab === 'POSITIONS' && `Open Positions (${portfolio?.positions?.length || 0})`}
              {tab === 'ORDERS' && `Simulated Orders (${orders.length})`}
              {tab === 'TRADES' && `Trade Executions (${trades.length})`}
            </button>
          ))}
        </div>

        <div className="p-3 overflow-x-auto">
          {activeTab === 'POSITIONS' && (
            <table className="w-full text-left text-xs font-mono">
              <thead>
                <tr className="text-gray-400 border-b border-[#2A3040]">
                  <th className="pb-2">Symbol</th>
                  <th className="pb-2">Quantity</th>
                  <th className="pb-2">Avg Buy Price</th>
                  <th className="pb-2">LTP</th>
                  <th className="pb-2">Unrealized P&L</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#1E2430]">
                {portfolio?.positions?.length ? (
                  portfolio.positions.map((p: any) => {
                    const isProfitable = p.unrealized_pnl >= 0;
                    return (
                      <tr key={p.id}>
                        <td className="py-2 text-white font-bold">{p.symbol}</td>
                        <td className="py-2 text-gray-200">{p.quantity}</td>
                        <td className="py-2 text-gray-200">₹{p.average_buy_price.toFixed(2)}</td>
                        <td className="py-2 text-gray-200">₹{p.current_price.toFixed(2)}</td>
                        <td className={`py-2 font-bold ${isProfitable ? 'text-emerald-400' : 'text-rose-400'}`}>
                          {isProfitable ? '+' : ''}₹{p.unrealized_pnl.toFixed(2)}
                        </td>
                      </tr>
                    );
                  })
                ) : (
                  <tr>
                    <td colSpan={5} className="py-4 text-center text-gray-500 font-sans">
                      No open positions. Use the BUY / SELL buttons to submit paper trades.
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          )}

          {activeTab === 'ORDERS' && (
            <table className="w-full text-left text-xs font-mono">
              <thead>
                <tr className="text-gray-400 border-b border-[#2A3040]">
                  <th className="pb-2">Time</th>
                  <th className="pb-2">Symbol</th>
                  <th className="pb-2">Side</th>
                  <th className="pb-2">Type</th>
                  <th className="pb-2">Qty</th>
                  <th className="pb-2">Status</th>
                  <th className="pb-2">Charges</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#1E2430]">
                {orders.length ? (
                  orders.slice(0, 10).map((o: any) => (
                    <tr key={o.id}>
                      <td className="py-2 text-gray-400">{new Date(o.created_at).toLocaleTimeString()}</td>
                      <td className="py-2 text-white font-bold">{o.symbol}</td>
                      <td className={`py-2 font-bold ${o.side === 'BUY' ? 'text-emerald-400' : 'text-rose-400'}`}>
                        {o.side}
                      </td>
                      <td className="py-2 text-gray-300">{o.order_type}</td>
                      <td className="py-2 text-gray-200">{o.quantity}</td>
                      <td className="py-2 text-emerald-400 font-semibold">{o.status}</td>
                      <td className="py-2 text-gray-300">₹{o.charges.toFixed(2)}</td>
                    </tr>
                  ))
                ) : (
                  <tr>
                    <td colSpan={7} className="py-4 text-center text-gray-500 font-sans">
                      No simulated orders submitted yet.
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          )}

          {activeTab === 'TRADES' && (
            <table className="w-full text-left text-xs font-mono">
              <thead>
                <tr className="text-gray-400 border-b border-[#2A3040]">
                  <th className="pb-2">Time</th>
                  <th className="pb-2">Symbol</th>
                  <th className="pb-2">Side</th>
                  <th className="pb-2">Qty</th>
                  <th className="pb-2">Execution Price</th>
                  <th className="pb-2">Realized P&L</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#1E2430]">
                {trades.length ? (
                  trades.slice(0, 10).map((t: any) => (
                    <tr key={t.id}>
                      <td className="py-2 text-gray-400">{new Date(t.executed_at).toLocaleTimeString()}</td>
                      <td className="py-2 text-white font-bold">{t.symbol}</td>
                      <td className={`py-2 font-bold ${t.side === 'BUY' ? 'text-emerald-400' : 'text-rose-400'}`}>
                        {t.side}
                      </td>
                      <td className="py-2 text-gray-200">{t.quantity}</td>
                      <td className="py-2 text-gray-200">₹{t.price.toFixed(2)}</td>
                      <td
                        className={`py-2 font-bold ${
                          t.realized_pnl >= 0 ? 'text-emerald-400' : 'text-rose-400'
                        }`}
                      >
                        {t.realized_pnl > 0 ? '+' : ''}₹{t.realized_pnl.toFixed(2)}
                      </td>
                    </tr>
                  ))
                ) : (
                  <tr>
                    <td colSpan={6} className="py-4 text-center text-gray-500 font-sans">
                      No simulated trade executions recorded yet.
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          )}
        </div>
      </div>

      {/* Simulated Order Modal */}
      <OrderModal
        isOpen={isOrderModalOpen}
        onClose={() => setIsOrderModalOpen(false)}
        symbol={selectedSymbol}
        lastPrice={currentQuote.last_price || 100}
        availableCash={portfolio?.available_cash || 1000000}
        onOrderSuccess={refreshUserData}
        initialSide={orderModalSide}
      />

    </div>
  );
}
