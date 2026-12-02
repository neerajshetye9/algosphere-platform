'use client';

import React, { useState, useEffect } from 'react';
import { useRouter } from 'next/navigation';
import { 
  Cpu, Plus, Trash2, Play, Save, CheckCircle, 
  AlertCircle, ArrowRight, Layers, Sliders 
} from 'lucide-react';
import { api, getAuthToken } from '@/lib/api';

const INDICATORS = ['EMA', 'SMA', 'RSI', 'MACD', 'VWAP', 'PRICE'];
const OPERATORS = [
  'CROSSES_ABOVE',
  'CROSSES_BELOW',
  'GREATER_THAN',
  'LESS_THAN',
  'EQUALS',
];

export default function StrategiesPage() {
  const router = useRouter();
  const [strategies, setStrategies] = useState<any[]>([]);
  const [name, setName] = useState('Momentum Breakout Strategy');
  const [description, setDescription] = useState('Enters when EMA 9 crosses above EMA 21 with RSI above 50');
  const [instrument, setInstrument] = useState('NIFTY50');
  const [timeframe, setTimeframe] = useState('5m');
  const [stopLossPct, setStopLossPct] = useState(1.5);
  const [targetPct, setTargetPct] = useState(3.0);
  const [positionSize, setPositionSize] = useState(25);

  // Entry Conditions State
  const [entryConditions, setEntryConditions] = useState<any[]>([
    {
      indicator: 'EMA',
      params: { period: 9 },
      operator: 'CROSSES_ABOVE',
      compare_to: 'INDICATOR',
      compare_indicator: 'EMA',
      compare_params: { period: 21 },
    },
    {
      indicator: 'RSI',
      params: { period: 14 },
      operator: 'GREATER_THAN',
      compare_to: 'VALUE',
      compare_value: 50.0,
    },
  ]);

  // Exit Conditions State
  const [exitConditions, setExitConditions] = useState<any[]>([
    {
      indicator: 'EMA',
      params: { period: 9 },
      operator: 'CROSSES_BELOW',
      compare_to: 'INDICATOR',
      compare_indicator: 'EMA',
      compare_params: { period: 21 },
    },
  ]);

  const [loading, setLoading] = useState(false);
  const [savedSuccess, setSavedSuccess] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    fetchStrategies();
  }, []);

  const fetchStrategies = () => {
    if (getAuthToken()) {
      api.getStrategies()
        .then(setStrategies)
        .catch((e) => console.error(e));
    }
  };

  const handleAddEntryCondition = () => {
    setEntryConditions([
      ...entryConditions,
      {
        indicator: 'RSI',
        params: { period: 14 },
        operator: 'GREATER_THAN',
        compare_to: 'VALUE',
        compare_value: 50.0,
      },
    ]);
  };

  const handleRemoveEntryCondition = (idx: number) => {
    setEntryConditions(entryConditions.filter((_, i) => i !== idx));
  };

  const handleAddExitCondition = () => {
    setExitConditions([
      ...exitConditions,
      {
        indicator: 'RSI',
        params: { period: 14 },
        operator: 'LESS_THAN',
        compare_to: 'VALUE',
        compare_value: 45.0,
      },
    ]);
  };

  const handleRemoveExitCondition = (idx: number) => {
    setExitConditions(exitConditions.filter((_, i) => i !== idx));
  };

  const loadPreset = (preset: 'ema' | 'rsi') => {
    if (preset === 'ema') {
      setName('EMA 9/21 Trend Crossover');
      setDescription('Long on EMA 9 crossing above EMA 21; exit on bearish cross.');
      setEntryConditions([{ indicator: 'EMA', params: { period: 9 }, operator: 'CROSSES_ABOVE', compare_to: 'INDICATOR', compare_indicator: 'EMA', compare_params: { period: 21 } }]);
      setExitConditions([{ indicator: 'EMA', params: { period: 9 }, operator: 'CROSSES_BELOW', compare_to: 'INDICATOR', compare_indicator: 'EMA', compare_params: { period: 21 } }]);
    } else {
      setName('RSI 30/70 Mean Reversion');
      setDescription('Long when RSI crosses back above 30; exit when RSI crosses above 70.');
      setEntryConditions([{ indicator: 'RSI', params: { period: 14 }, operator: 'CROSSES_ABOVE', compare_to: 'VALUE', compare_value: 30 }]);
      setExitConditions([{ indicator: 'RSI', params: { period: 14 }, operator: 'CROSSES_ABOVE', compare_to: 'VALUE', compare_value: 70 }]);
    }
  };

  const handleSaveStrategy = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setLoading(true);

    try {
      const payload = {
        name,
        description,
        instrument,
        exchange: 'NSE',
        timeframe,
        entry_conditions: {
          logic: 'AND',
          conditions: entryConditions,
        },
        exit_conditions: {
          logic: 'OR',
          conditions: exitConditions,
        },
        stop_loss_pct: stopLossPct,
        target_pct: targetPct,
        position_size: positionSize,
      };

      await api.createStrategy(payload);
      setSavedSuccess(true);
      fetchStrategies();
      setTimeout(() => setSavedSuccess(false), 2500);
    } catch (err: any) {
      setError(err.message || 'Failed to save strategy');
    } finally {
      setLoading(false);
    }
  };

  const handleDeleteStrategy = async (id: string) => {
    try {
      await api.deleteStrategy(id);
      fetchStrategies();
    } catch (e) {
      console.error(e);
    }
  };

  return (
    <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 py-6 space-y-6">
      
      {/* Header */}
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4 pb-4 border-b border-[#2A3040]">
        <div>
          <h1 className="text-2xl font-bold text-white flex items-center space-x-2">
            <Cpu className="w-6 h-6 text-blue-500" />
            <span>Visual Strategy Builder</span>
          </h1>
          <p className="text-xs text-gray-400 mt-1">
            Construct rule-based quantitative strategies with zero coding using structured condition trees.
          </p>
        </div>

        <button
          onClick={() => router.push('/backtest')}
          className="px-4 py-2 rounded-lg bg-emerald-600 hover:bg-emerald-700 text-white font-semibold text-xs shadow-md shadow-emerald-500/20 flex items-center space-x-2 transition self-start sm:self-auto"
        >
          <Play className="w-3.5 h-3.5 fill-current" />
          <span>Launch Backtest Workspace</span>
        </button>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
        
        {/* Left 2 Cols: Form Builder */}
        <form onSubmit={handleSaveStrategy} className="lg:col-span-2 space-y-5">

          <div className="rounded-xl border border-[#2A3040] bg-[#151922] p-4">
            <div className="mb-3 text-xs font-bold uppercase tracking-wider text-gray-300">Starter strategies</div>
            <div className="flex flex-wrap gap-2">
              <button type="button" onClick={() => loadPreset('ema')} className="rounded-lg border border-[#354054] px-3 py-2 text-xs text-gray-200 hover:border-blue-500">EMA 9/21 trend crossover</button>
              <button type="button" onClick={() => loadPreset('rsi')} className="rounded-lg border border-[#354054] px-3 py-2 text-xs text-gray-200 hover:border-blue-500">RSI 30/70 mean reversion</button>
            </div>
            <p className="mt-2 text-[11px] text-gray-500">Rule templates for research. Costs, fills, and historical coverage affect results; backtest before paper testing.</p>
          </div>
          
          {savedSuccess && (
            <div className="p-3 rounded-lg bg-emerald-500/10 border border-emerald-500/30 text-emerald-400 text-xs flex items-center space-x-2">
              <CheckCircle className="w-4 h-4 shrink-0" />
              <span>Strategy saved successfully and ready for backtesting!</span>
            </div>
          )}

          {error && (
            <div className="p-3 rounded-lg bg-rose-500/10 border border-rose-500/30 text-rose-400 text-xs flex items-center space-x-2">
              <AlertCircle className="w-4 h-4 shrink-0" />
              <span>{error}</span>
            </div>
          )}

          {/* General Information Card */}
          <div className="p-4 rounded-xl bg-[#151922] border border-[#2A3040] space-y-4">
            <h3 className="text-xs font-bold text-gray-300 uppercase tracking-wider flex items-center space-x-2">
              <Sliders className="w-4 h-4 text-blue-400" />
              <span>General Settings</span>
            </h3>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
              <div>
                <label className="block text-xs text-gray-400 mb-1">Strategy Name</label>
                <input
                  type="text"
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  required
                  className="w-full bg-[#0B0E14] border border-[#2A3040] rounded-lg px-3 py-2 text-xs sm:text-sm text-white focus:outline-none focus:border-blue-500"
                />
              </div>

              <div>
                <label className="block text-xs text-gray-400 mb-1">Instrument (Symbol or Upstox Key)</label>
                <input
                  type="text"
                  list="upstox-strategy-symbols"
                  value={instrument}
                  onChange={(e) => setInstrument(e.target.value)}
                  placeholder="RELIANCE, TCS, NIFTY50, NSE_EQ|..."
                  className="w-full bg-[#0B0E14] border border-[#2A3040] rounded-lg px-3 py-2 text-xs sm:text-sm text-white focus:outline-none focus:border-blue-500 font-mono"
                  required
                />
                <datalist id="upstox-strategy-symbols">
                  <option value="NIFTY50" />
                  <option value="BANKNIFTY" />
                  <option value="RELIANCE" />
                  <option value="TCS" />
                  <option value="INFY" />
                  <option value="HDFCBANK" />
                  <option value="ICICIBANK" />
                  <option value="SBIN" />
                  <option value="TATAMOTORS" />
                </datalist>
              </div>

              <div className="sm:col-span-2">
                <label className="block text-xs text-gray-400 mb-1">Description</label>
                <input
                  type="text"
                  value={description}
                  onChange={(e) => setDescription(e.target.value)}
                  className="w-full bg-[#0B0E14] border border-[#2A3040] rounded-lg px-3 py-2 text-xs sm:text-sm text-white focus:outline-none focus:border-blue-500"
                />
              </div>

              <div>
                <label className="block text-xs text-gray-400 mb-1">Timeframe</label>
                <select
                  value={timeframe}
                  onChange={(e) => setTimeframe(e.target.value)}
                  className="w-full bg-[#0B0E14] border border-[#2A3040] rounded-lg px-3 py-2 text-xs sm:text-sm text-white focus:outline-none focus:border-blue-500"
                >
                  <option value="1m">1 Minute</option>
                  <option value="5m">5 Minutes</option>
                  <option value="15m">15 Minutes</option>
                  <option value="30m">30 Minutes</option>
                  <option value="1h">1 Hour</option>
                  <option value="1d">1 Day</option>
                </select>
              </div>

              <div>
                <label className="block text-xs text-gray-400 mb-1">Position Size (Qty)</label>
                <input
                  type="number"
                  min="1"
                  value={positionSize}
                  onChange={(e) => setPositionSize(parseInt(e.target.value) || 1)}
                  className="w-full bg-[#0B0E14] border border-[#2A3040] rounded-lg px-3 py-2 text-xs sm:text-sm text-white focus:outline-none focus:border-blue-500 font-mono"
                />
              </div>
            </div>
          </div>

          {/* ENTRY CONDITIONS CARD */}
          <div className="p-4 rounded-xl bg-[#151922] border border-[#2A3040] space-y-3">
            <div className="flex items-center justify-between">
              <h3 className="text-xs font-bold text-emerald-400 uppercase tracking-wider flex items-center space-x-2">
                <span className="w-2 h-2 rounded-full bg-emerald-400"></span>
                <span>Entry Conditions (AND Logic)</span>
              </h3>
              <button
                type="button"
                onClick={handleAddEntryCondition}
                className="px-2.5 py-1 rounded bg-[#1E2430] hover:bg-[#2A3040] text-emerald-400 text-xs font-semibold flex items-center space-x-1 transition"
              >
                <Plus className="w-3.5 h-3.5" />
                <span>Add Condition</span>
              </button>
            </div>

            <div className="space-y-2">
              {entryConditions.map((cond, idx) => (
                <div
                  key={idx}
                  className="p-3 rounded-lg bg-[#0B0E14] border border-[#2A3040] flex flex-wrap items-center gap-2 text-xs"
                >
                  <span className="font-bold text-gray-400 w-6">#{idx + 1}</span>

                  {/* Indicator A */}
                  <select
                    value={cond.indicator}
                    onChange={(e) => {
                      const updated = [...entryConditions];
                      updated[idx].indicator = e.target.value;
                      setEntryConditions(updated);
                    }}
                    className="bg-[#151922] border border-[#2A3040] rounded px-2 py-1 text-white font-mono"
                  >
                    {INDICATORS.map((ind) => (
                      <option key={ind} value={ind}>{ind}</option>
                    ))}
                  </select>

                  {/* Period A */}
                  {cond.indicator !== 'PRICE' && cond.indicator !== 'VWAP' && (
                    <input
                      type="number"
                      value={cond.params.period || 14}
                      onChange={(e) => {
                        const updated = [...entryConditions];
                        updated[idx].params.period = parseInt(e.target.value) || 14;
                        setEntryConditions(updated);
                      }}
                      className="w-16 bg-[#151922] border border-[#2A3040] rounded px-2 py-1 text-white font-mono"
                      placeholder="Period"
                    />
                  )}

                  {/* Operator */}
                  <select
                    value={cond.operator}
                    onChange={(e) => {
                      const updated = [...entryConditions];
                      updated[idx].operator = e.target.value;
                      setEntryConditions(updated);
                    }}
                    className="bg-[#151922] border border-[#2A3040] rounded px-2 py-1 text-blue-400 font-semibold font-mono"
                  >
                    {OPERATORS.map((op) => (
                      <option key={op} value={op}>{op}</option>
                    ))}
                  </select>

                  {/* Compare Target */}
                  {cond.compare_to === 'INDICATOR' ? (
                    <div className="flex items-center space-x-1">
                      <select
                        value={cond.compare_indicator || 'EMA'}
                        onChange={(e) => {
                          const updated = [...entryConditions];
                          updated[idx].compare_indicator = e.target.value;
                          setEntryConditions(updated);
                        }}
                        className="bg-[#151922] border border-[#2A3040] rounded px-2 py-1 text-white font-mono"
                      >
                        {INDICATORS.map((ind) => (
                          <option key={ind} value={ind}>{ind}</option>
                        ))}
                      </select>
                      <input
                        type="number"
                        value={cond.compare_params?.period || 21}
                        onChange={(e) => {
                          const updated = [...entryConditions];
                          updated[idx].compare_params = { period: parseInt(e.target.value) || 21 };
                          setEntryConditions(updated);
                        }}
                        className="w-16 bg-[#151922] border border-[#2A3040] rounded px-2 py-1 text-white font-mono"
                        placeholder="Period"
                      />
                    </div>
                  ) : (
                    <input
                      type="number"
                      step="0.5"
                      value={cond.compare_value || 50}
                      onChange={(e) => {
                        const updated = [...entryConditions];
                        updated[idx].compare_value = parseFloat(e.target.value) || 0;
                        setEntryConditions(updated);
                      }}
                      className="w-20 bg-[#151922] border border-[#2A3040] rounded px-2 py-1 text-white font-mono"
                      placeholder="Value"
                    />
                  )}

                  <button
                    type="button"
                    onClick={() => handleRemoveEntryCondition(idx)}
                    className="ml-auto p-1 text-gray-500 hover:text-rose-400 transition"
                  >
                    <Trash2 className="w-4 h-4" />
                  </button>
                </div>
              ))}
            </div>
          </div>

          {/* EXIT & RISK MANAGEMENT CARD */}
          <div className="p-4 rounded-xl bg-[#151922] border border-[#2A3040] space-y-4">
            <div className="flex items-center justify-between">
              <h3 className="text-xs font-bold text-rose-400 uppercase tracking-wider flex items-center space-x-2">
                <span className="w-2 h-2 rounded-full bg-rose-400"></span>
                <span>Exit Rules & Risk Management</span>
              </h3>
              <button
                type="button"
                onClick={handleAddExitCondition}
                className="px-2.5 py-1 rounded bg-[#1E2430] hover:bg-[#2A3040] text-rose-400 text-xs font-semibold flex items-center space-x-1 transition"
              >
                <Plus className="w-3.5 h-3.5" />
                <span>Add Exit Condition</span>
              </button>
            </div>

            {/* Stop Loss & Target Profit */}
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-4 pt-1">
              <div>
                <label className="block text-xs text-gray-400 mb-1">Stop Loss (% of entry)</label>
                <input
                  type="number"
                  step="0.1"
                  min="0.1"
                  max="50"
                  value={stopLossPct}
                  onChange={(e) => setStopLossPct(parseFloat(e.target.value) || 1.5)}
                  className="w-full bg-[#0B0E14] border border-[#2A3040] rounded-lg px-3 py-2 text-xs sm:text-sm text-rose-400 font-mono font-bold focus:outline-none focus:border-rose-500"
                />
              </div>

              <div>
                <label className="block text-xs text-gray-400 mb-1">Target Profit (% of entry)</label>
                <input
                  type="number"
                  step="0.1"
                  min="0.1"
                  max="100"
                  value={targetPct}
                  onChange={(e) => setTargetPct(parseFloat(e.target.value) || 3.0)}
                  className="w-full bg-[#0B0E14] border border-[#2A3040] rounded-lg px-3 py-2 text-xs sm:text-sm text-emerald-400 font-mono font-bold focus:outline-none focus:border-emerald-500"
                />
              </div>
            </div>
          </div>

          {/* Submit Strategy Button */}
          <button
            type="submit"
            disabled={loading}
            className="w-full py-3 rounded-lg bg-blue-600 hover:bg-blue-700 text-white font-bold text-sm shadow-lg shadow-blue-500/20 transition flex items-center justify-center space-x-2 disabled:opacity-50"
          >
            <Save className="w-4 h-4" />
            <span>{loading ? 'Saving Strategy...' : 'Save Strategy Configuration'}</span>
          </button>
        </form>

        {/* Right 1 Col: Saved Strategies List */}
        <div className="space-y-4">
          <h3 className="text-sm font-bold text-white flex items-center space-x-2">
            <Layers className="w-4 h-4 text-blue-400" />
            <span>Saved Strategies ({strategies.length})</span>
          </h3>

          <div className="space-y-3">
            {strategies.map((strat) => (
              <div
                key={strat.id}
                className="p-4 rounded-xl bg-[#151922] border border-[#2A3040] hover:border-blue-500/30 transition space-y-2"
              >
                <div className="flex justify-between items-start">
                  <h4 className="text-xs font-bold text-white leading-snug">{strat.name}</h4>
                  <button
                    onClick={() => handleDeleteStrategy(strat.id)}
                    className="text-gray-500 hover:text-rose-400 p-1"
                    title="Delete strategy"
                  >
                    <Trash2 className="w-3.5 h-3.5" />
                  </button>
                </div>

                <p className="text-[11px] text-gray-400 line-clamp-2">{strat.description}</p>

                <div className="flex items-center space-x-2 text-[10px] font-mono text-gray-400">
                  <span className="px-1.5 py-0.5 rounded bg-[#0B0E14] text-blue-400 font-semibold">{strat.instrument}</span>
                  <span className="px-1.5 py-0.5 rounded bg-[#0B0E14]">{strat.timeframe}</span>
                  <span className="text-rose-400">SL: {strat.stop_loss_pct}%</span>
                  <span className="text-emerald-400">TP: {strat.target_pct}%</span>
                </div>

                <div className="pt-2 border-t border-[#1E2430]">
                  <button
                    onClick={() => router.push(`/backtest?strategy_id=${strat.id}`)}
                    className="w-full py-1.5 rounded bg-blue-600/15 hover:bg-blue-600/25 border border-blue-500/30 text-blue-400 text-xs font-semibold flex items-center justify-center space-x-1 transition"
                  >
                    <Play className="w-3 h-3 fill-current" />
                    <span>Backtest This Strategy</span>
                  </button>
                </div>
              </div>
            ))}
          </div>
        </div>

      </div>

    </div>
  );
}
