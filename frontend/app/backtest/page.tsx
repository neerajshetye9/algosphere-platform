'use client';

import React, { useState, useEffect, Suspense } from 'react';
import { useSearchParams } from 'next/navigation';
import { 
  History, Play, TrendingUp, TrendingDown, Percent, Award, 
  Activity, DollarSign, RefreshCw, AlertCircle, CheckCircle, ChevronDown 
} from 'lucide-react';
import { api, getAuthToken } from '@/lib/api';

function BacktestContent() {
  const searchParams = useSearchParams();
  const preselectedStrategyId = searchParams?.get('strategy_id') || '';

  const [strategies, setStrategies] = useState<any[]>([]);
  const [instruments, setInstruments] = useState<any[]>([]);
  const [selectedStrategyId, setSelectedStrategyId] = useState(preselectedStrategyId);
  const [symbol, setSymbol] = useState('NIFTY50');
  const [timeframe, setTimeframe] = useState('5m');
  const [startDate, setStartDate] = useState(() => new Date(Date.now() - 25 * 86400000).toISOString().slice(0, 10));
  const [endDate, setEndDate] = useState(() => new Date().toISOString().slice(0, 10));
  const [capital, setCapital] = useState(1000000);
  const [slippage, setSlippage] = useState(0.05);
  const [brokerage, setBrokerage] = useState(20.0);

  const [loading, setLoading] = useState(false);
  const [result, setResult] = useState<any>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api.getInstruments('', undefined, 100).then(setInstruments).catch(() => {});
    if (getAuthToken()) {
      api.getStrategies()
        .then((data) => {
          setStrategies(data);
          if (!selectedStrategyId && data.length > 0) {
            setSelectedStrategyId(data[0].id);
          }
        })
        .catch((e) => console.error(e));
    }
  }, []);

  const handleRunBacktest = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setLoading(true);
    setResult(null);

    try {
      const payload: any = {
        symbol,
        timeframe,
        start_date: startDate,
        end_date: endDate,
        initial_capital: capital,
        slippage_pct: slippage,
        brokerage_per_trade: brokerage,
      };

      if (selectedStrategyId) {
        payload.strategy_id = selectedStrategyId;
      }

      const res = await api.runBacktest(payload);
      setResult(res);
    } catch (err: any) {
      setError(err.message || 'Backtest execution failed. Ensure Parquet dataset covers the requested range.');
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 py-6 space-y-6">
      
      {/* Header */}
      <div className="pb-4 border-b border-[#2A3040]">
        <h1 className="text-2xl font-bold text-white flex items-center space-x-2">
          <History className="w-6 h-6 text-blue-500" />
          <span>Historical Strategy Backtesting</span>
        </h1>
        <p className="text-xs text-gray-400 mt-1">
          Simulate performance against Upstox V3 historical & intraday candles across all NSE/BSE/MCX instruments with zero look-ahead bias.
        </p>
      </div>

      {/* Backtest Configuration Card */}
      <form onSubmit={handleRunBacktest} className="p-5 rounded-xl bg-[#151922] border border-[#2A3040] space-y-4">
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
          
          {/* Strategy Dropdown */}
          <div className="sm:col-span-2">
            <label className="block text-xs font-semibold text-gray-300 mb-1">Select Strategy</label>
            <select
              value={selectedStrategyId}
              onChange={(e) => {
                setSelectedStrategyId(e.target.value);
                const match = strategies.find((s) => s.id === e.target.value);
                if (match) {
                  setSymbol(match.instrument);
                  setTimeframe(match.timeframe);
                }
              }}
              className="w-full bg-[#0B0E14] border border-[#2A3040] rounded-lg px-3 py-2 text-xs sm:text-sm text-white focus:outline-none focus:border-blue-500 font-medium"
            >
              {strategies.map((s) => (
                <option key={s.id} value={s.id}>
                  {s.name} ({s.instrument} — {s.timeframe})
                </option>
              ))}
            </select>
          </div>

          {/* Instrument */}
          <div>
            <label className="block text-xs font-semibold text-gray-300 mb-1">Instrument (Symbol or Key)</label>
            <input
              type="text"
              list="upstox-backtest-symbols"
              value={symbol}
              onChange={(e) => setSymbol(e.target.value)}
              placeholder="RELIANCE, NIFTY50, NSE_EQ|..."
              className="w-full bg-[#0B0E14] border border-[#2A3040] rounded-lg px-3 py-2 text-xs sm:text-sm text-white focus:outline-none focus:border-blue-500 font-mono"
              required
            />
            <datalist id="upstox-backtest-symbols">
              {instruments.map((inst) => (
                <option key={inst.instrument_key || inst.symbol} value={inst.symbol}>
                  {inst.name} ({inst.segment})
                </option>
              ))}
            </datalist>
          </div>

          {/* Timeframe */}
          <div>
            <label className="block text-xs font-semibold text-gray-300 mb-1">Timeframe</label>
            <select
              value={timeframe}
              onChange={(e) => setTimeframe(e.target.value)}
              className="w-full bg-[#0B0E14] border border-[#2A3040] rounded-lg px-3 py-2 text-xs sm:text-sm text-white focus:outline-none focus:border-blue-500 font-mono"
            >
              <option value="1m">1m</option>
              <option value="5m">5m</option>
              <option value="15m">15m</option>
              <option value="30m">30m</option>
              <option value="1h">1h</option>
              <option value="1d">1d</option>
            </select>
          </div>

          {/* Date Range */}
          <div>
            <label className="block text-xs font-semibold text-gray-300 mb-1">Start Date</label>
            <input
              type="date"
              value={startDate}
              onChange={(e) => setStartDate(e.target.value)}
              className="w-full bg-[#0B0E14] border border-[#2A3040] rounded-lg px-3 py-2 text-xs sm:text-sm text-white focus:outline-none focus:border-blue-500 font-mono"
              required
            />
          </div>

          <div>
            <label className="block text-xs font-semibold text-gray-300 mb-1">End Date</label>
            <input
              type="date"
              value={endDate}
              onChange={(e) => setEndDate(e.target.value)}
              className="w-full bg-[#0B0E14] border border-[#2A3040] rounded-lg px-3 py-2 text-xs sm:text-sm text-white focus:outline-none focus:border-blue-500 font-mono"
              required
            />
          </div>

          {/* Initial Capital */}
          <div>
            <label className="block text-xs font-semibold text-gray-300 mb-1">Initial Capital (₹)</label>
            <input
              type="number"
              value={capital}
              onChange={(e) => setCapital(parseFloat(e.target.value) || 100000)}
              className="w-full bg-[#0B0E14] border border-[#2A3040] rounded-lg px-3 py-2 text-xs sm:text-sm text-white focus:outline-none focus:border-blue-500 font-mono"
              required
            />
          </div>

          {/* Brokerage & Slippage */}
          <div>
            <label className="block text-xs font-semibold text-gray-300 mb-1">Flat Brokerage (₹)</label>
            <input
              type="number"
              value={brokerage}
              onChange={(e) => setBrokerage(parseFloat(e.target.value) || 20)}
              className="w-full bg-[#0B0E14] border border-[#2A3040] rounded-lg px-3 py-2 text-xs sm:text-sm text-white focus:outline-none focus:border-blue-500 font-mono"
            />
          </div>

        </div>

        {error && (
          <div className="p-3 rounded-lg bg-rose-500/10 border border-rose-500/30 text-rose-400 text-xs flex items-center space-x-2">
            <AlertCircle className="w-4 h-4 shrink-0" />
            <span>{error}</span>
          </div>
        )}

        <button
          type="submit"
          disabled={loading}
          className="w-full py-3 rounded-lg bg-blue-600 hover:bg-blue-700 text-white font-bold text-xs sm:text-sm shadow-lg shadow-blue-500/25 flex items-center justify-center space-x-2 transition disabled:opacity-50"
        >
          {loading ? (
            <>
              <RefreshCw className="w-4 h-4 animate-spin" />
              <span>Simulating Historical Trades...</span>
            </>
          ) : (
            <>
              <Play className="w-4 h-4 fill-current" />
              <span>Execute Historical Backtest</span>
            </>
          )}
        </button>
      </form>

      {/* Results Section */}
      {result && (
        <div className="space-y-6 animate-fadeIn">
          
          {/* Key Metrics Cards */}
          <div className="grid grid-cols-2 sm:grid-cols-4 lg:grid-cols-8 gap-3">
            
            <div className="p-3 rounded-xl bg-[#151922] border border-[#2A3040]">
              <div className="text-[10px] text-gray-400 uppercase tracking-wider">Total Return</div>
              <div
                className={`text-base font-bold font-mono mt-1 ${
                  result.total_return_pct >= 0 ? 'text-emerald-400' : 'text-rose-400'
                }`}
              >
                {result.total_return_pct >= 0 ? '+' : ''}{result.total_return_pct}%
              </div>
            </div>

            <div className="p-3 rounded-xl bg-[#151922] border border-[#2A3040]">
              <div className="text-[10px] text-gray-400 uppercase tracking-wider">Net P&L</div>
              <div
                className={`text-base font-bold font-mono mt-1 ${
                  result.net_pnl >= 0 ? 'text-emerald-400' : 'text-rose-400'
                }`}
              >
                {result.net_pnl >= 0 ? '+' : ''}₹{Number(result.net_pnl).toLocaleString('en-IN')}
              </div>
            </div>

            <div className="p-3 rounded-xl bg-[#151922] border border-[#2A3040]">
              <div className="text-[10px] text-gray-400 uppercase tracking-wider">Win Rate</div>
              <div className="text-base font-bold font-mono text-white mt-1">
                {result.win_rate_pct}%
              </div>
            </div>

            <div className="p-3 rounded-xl bg-[#151922] border border-[#2A3040]">
              <div className="text-[10px] text-gray-400 uppercase tracking-wider">Total Trades</div>
              <div className="text-base font-bold font-mono text-white mt-1">
                {result.total_trades}
              </div>
            </div>

            <div className="p-3 rounded-xl bg-[#151922] border border-[#2A3040]">
              <div className="text-[10px] text-gray-400 uppercase tracking-wider">W / L Trades</div>
              <div className="text-base font-bold font-mono text-gray-300 mt-1">
                <span className="text-emerald-400">{result.winning_trades}</span> /{' '}
                <span className="text-rose-400">{result.losing_trades}</span>
              </div>
            </div>

            <div className="p-3 rounded-xl bg-[#151922] border border-[#2A3040]">
              <div className="text-[10px] text-gray-400 uppercase tracking-wider">Max Drawdown</div>
              <div className="text-base font-bold font-mono text-rose-400 mt-1">
                {result.max_drawdown_pct}%
              </div>
            </div>

            <div className="p-3 rounded-xl bg-[#151922] border border-[#2A3040]">
              <div className="text-[10px] text-gray-400 uppercase tracking-wider">Profit Factor</div>
              <div className="text-base font-bold font-mono text-white mt-1">
                {result.profit_factor}
              </div>
            </div>

            <div className="p-3 rounded-xl bg-[#151922] border border-[#2A3040]">
              <div className="text-[10px] text-gray-400 uppercase tracking-wider">Sharpe Ratio</div>
              <div className="text-base font-bold font-mono text-white mt-1">
                {result.sharpe_ratio}
              </div>
            </div>

          </div>

          {/* Equity Curve Display */}
          {result.equity_curve && result.equity_curve.length > 0 && (
            <div className="p-5 rounded-xl bg-[#151922] border border-[#2A3040] space-y-3">
              <h3 className="text-xs font-bold text-gray-300 uppercase tracking-wider flex items-center space-x-2">
                <TrendingUp className="w-4 h-4 text-emerald-400" />
                <span>Mark-to-Market Equity Curve</span>
              </h3>
              <div className="h-44 flex items-end space-x-1 pt-4 border-b border-[#2A3040] overflow-x-auto">
                {result.equity_curve.map((pt: any, idx: number) => {
                  const minEq = Math.min(...result.equity_curve.map((p: any) => p.equity));
                  const maxEq = Math.max(...result.equity_curve.map((p: any) => p.equity));
                  const range = maxEq - minEq || 1;
                  const heightPct = Math.max(8, ((pt.equity - minEq) / range) * 100);
                  const isProfit = pt.equity >= capital;
                  return (
                    <div
                      key={idx}
                      title={`${pt.timestamp}: ₹${pt.equity.toFixed(2)} (DD: ${pt.drawdown_pct}%)`}
                      className="group relative flex-1 min-w-[3px] rounded-t transition"
                    >
                      <div
                        style={{ height: `${heightPct}%` }}
                        className={`w-full ${isProfit ? 'bg-emerald-500/80 group-hover:bg-emerald-400' : 'bg-rose-500/80 group-hover:bg-rose-400'}`}
                      />
                    </div>
                  );
                })}
              </div>
              <div className="flex justify-between text-[10px] font-mono text-gray-500">
                <span>Start: {result.equity_curve[0]?.timestamp}</span>
                <span>End: {result.equity_curve[result.equity_curve.length - 1]?.timestamp}</span>
              </div>
            </div>
          )}

          {/* Executed Trades Table */}
          <div className="p-5 rounded-xl bg-[#151922] border border-[#2A3040] space-y-3">
            <h3 className="text-xs font-bold text-gray-300 uppercase tracking-wider">
              Trade-by-Trade Performance Log ({result.trades?.length || 0} Trades)
            </h3>

            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs font-mono">
                <thead>
                  <tr className="text-gray-400 border-b border-[#2A3040]">
                    <th className="pb-2">Side</th>
                    <th className="pb-2">Entry Time</th>
                    <th className="pb-2">Entry Price</th>
                    <th className="pb-2">Exit Time</th>
                    <th className="pb-2">Exit Price</th>
                    <th className="pb-2">Qty</th>
                    <th className="pb-2">Charges</th>
                    <th className="pb-2">Net P&L</th>
                    <th className="pb-2">Exit Reason</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[#1E2430]">
                  {result.trades?.map((t: any, idx: number) => {
                    const isWin = t.pnl > 0;
                    return (
                      <tr key={idx} className="hover:bg-[#1E2430]/50 transition">
                        <td className="py-2.5 font-bold text-emerald-400">{t.side}</td>
                        <td className="py-2.5 text-gray-400">{t.entry_time}</td>
                        <td className="py-2.5 text-white">₹{t.entry_price.toFixed(2)}</td>
                        <td className="py-2.5 text-gray-400">{t.exit_time}</td>
                        <td className="py-2.5 text-white">₹{t.exit_price.toFixed(2)}</td>
                        <td className="py-2.5 text-gray-300">{t.quantity}</td>
                        <td className="py-2.5 text-gray-400">₹{t.charges.toFixed(2)}</td>
                        <td className={`py-2.5 font-bold ${isWin ? 'text-emerald-400' : 'text-rose-400'}`}>
                          {isWin ? '+' : ''}₹{t.pnl.toFixed(2)}
                        </td>
                        <td className="py-2.5">
                          <span
                            className={`px-1.5 py-0.5 rounded text-[10px] font-semibold ${
                              t.exit_reason === 'TARGET'
                                ? 'bg-emerald-500/15 text-emerald-400'
                                : t.exit_reason === 'STOP_LOSS'
                                ? 'bg-rose-500/15 text-rose-400'
                                : 'bg-blue-500/15 text-blue-400'
                            }`}
                          >
                            {t.exit_reason}
                          </span>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </div>

        </div>
      )}

    </div>
  );
}

export default function BacktestPage() {
  return (
    <Suspense fallback={
      <div className="p-8 text-center text-xs text-gray-400">
        <RefreshCw className="w-5 h-5 animate-spin mx-auto mb-2 text-blue-500" />
        Loading Backtest Workspace...
      </div>
    }>
      <BacktestContent />
    </Suspense>
  );
}
