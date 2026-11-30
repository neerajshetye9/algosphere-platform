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
    api.getCandles(selectedSymbol, timeframe, undefined, undefined, 300)
      .then((data) => {
        setCandles(data);
      })
      .catch((e) => console.error(e))
      .finally(() => setLoadingChart(false));
  }, [selectedSymbol, timeframe]);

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
    <div className="max-w-7xl mx-auto px-2 sm:px-4 lg:px-6 py-3 space-y-3">
      
      {/* Top Ticker Bar */}
      <div className="grid grid-cols-2 sm:grid-cols-4 lg:grid-cols-8 gap-2">
        {instruments.slice(0, 8).map((inst) => {
          const q = quotes[inst.symbol];
          const isSelected = inst.symbol === selectedSymbol;
          const isPositive = (q?.change || 0) >= 0;
          return (
            <button
              key={inst.symbol}
              onClick={() => setSelectedSymbol(inst.symbol)}
              className={`p-2 rounded-lg border text-left transition ${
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
      <div className="grid grid-cols-1 lg:grid-cols-4 gap-3">
        
        {/* Left Column: Watchlist & Search (Desktop 1 col, Mobile full) */}
        <div className="lg:col-span-1 bg-[#151922] border border-[#2A3040] rounded-lg p-3 flex flex-col h-[400px] lg:h-[620px]">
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
                <div
                  key={inst.symbol}
                  onClick={() => setSelectedSymbol(inst.symbol)}
                  className={`py-2 px-2 flex items-center justify-between cursor-pointer rounded-md transition ${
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
                </div>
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
        <div className="lg:col-span-3 space-y-3 flex flex-col">
          
          {/* Controls Header: Timeframe + Buy/Sell Triggers */}
          <div className="flex flex-wrap items-center justify-between gap-2 bg-[#151922] border border-[#2A3040] rounded-lg p-2.5">
            
            {/* Timeframe selector */}
            <div className="flex items-center space-x-1">
              {(['1m', '2m', '3m', '5m', '10m', '15m', '30m', '45m', '1h', '4h', '1d', '1w', '1mo', '1y'] as const).map((tf) => (
                <button
                  key={tf}
                  onClick={() => setTimeframe(tf)}
                  className={`px-2.5 py-1 rounded text-xs font-mono font-semibold transition ${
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
            <div className="flex items-center space-x-2">
              <button
                onClick={() => {
                  setOrderModalSide('BUY');
                  setIsOrderModalOpen(true);
                }}
                className="px-4 py-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-700 text-white font-bold text-xs shadow-md shadow-emerald-500/20 transition flex items-center space-x-1"
              >
                <span>BUY</span>
                <span className="font-mono text-[10px] opacity-80">₹{currentQuote.last_price?.toFixed(2)}</span>
              </button>
              <button
                onClick={() => {
                  setOrderModalSide('SELL');
                  setIsOrderModalOpen(true);
                }}
                className="px-4 py-1.5 rounded-lg bg-rose-600 hover:bg-rose-700 text-white font-bold text-xs shadow-md shadow-rose-500/20 transition flex items-center space-x-1"
              >
                <span>SELL</span>
                <span className="font-mono text-[10px] opacity-80">₹{currentQuote.last_price?.toFixed(2)}</span>
              </button>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2 rounded-lg border border-[#2A3040] bg-[#151922] px-3 py-2 text-[11px]">
            <span className="mr-1 font-semibold uppercase tracking-wide text-gray-400">Overlays</span>
            {['EMA 9', 'EMA 21', 'SMA 20', 'VWAP'].map((overlay) => (
              <label key={overlay} className="flex cursor-pointer items-center gap-1.5 text-gray-300">
                <input type="checkbox" checked={overlays.includes(overlay)} onChange={(e) => setOverlays((prev) => e.target.checked ? [...prev, overlay] : prev.filter((x) => x !== overlay))} className="accent-blue-500" />
                {overlay}
              </label>
            ))}
            <span className="ml-auto text-gray-500">More studies can be added through the indicator engine.</span>
          </div>

          {/* Interactive TradingView Chart */}
          <div className="flex-1 min-h-[420px]">
            {loadingChart ? (
              <div className="w-full h-[420px] bg-[#0B0E14] border border-[#2A3040] rounded-lg flex items-center justify-center text-xs text-gray-400">
                <RefreshCw className="w-5 h-5 animate-spin mr-2 text-blue-500" />
                Loading Parquet candlestick dataset...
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
      <div className="bg-[#151922] border border-[#2A3040] rounded-lg overflow-hidden">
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
