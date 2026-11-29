'use client';

import React, { useState, useEffect } from 'react';
import { 
  PieChart, Activity, Target, ShieldCheck, 
  TrendingUp, Award, BarChart3, RefreshCw 
} from 'lucide-react';
import { api, getAuthToken } from '@/lib/api';

export default function AnalyticsPage() {
  const [data, setData] = useState<any>(null);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    if (getAuthToken()) {
      setLoading(true);
      api.getAnalytics()
        .then(setData)
        .catch((e) => console.error(e))
        .finally(() => setLoading(false));
    }
  }, []);

  return (
    <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 py-6 space-y-6">
      
      {/* Header */}
      <div className="pb-4 border-b border-[#2A3040]">
        <h1 className="text-2xl font-bold text-white flex items-center space-x-2">
          <PieChart className="w-6 h-6 text-blue-500" />
          <span>Performance & Risk Analytics</span>
        </h1>
        <p className="text-xs text-gray-400 mt-1">
          Quantitative metrics, trade distribution, win rate, and virtual brokerage costs.
        </p>
      </div>

      {/* Grid of Key Analytics */}
      <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-4">
        
        <div className="p-5 rounded-xl bg-[#151922] border border-[#2A3040] space-y-2">
          <div className="flex items-center justify-between text-gray-400 text-xs">
            <span>Overall Win Rate</span>
            <Target className="w-4 h-4 text-emerald-400" />
          </div>
          <div className="text-2xl font-bold font-mono text-white">
            {data?.win_rate_pct || 0}%
          </div>
          <div className="text-[11px] text-gray-400">
            {data?.winning_trades || 0} wins out of {data?.total_paper_trades || 0} executed trades
          </div>
        </div>

        <div className="p-5 rounded-xl bg-[#151922] border border-[#2A3040] space-y-2">
          <div className="flex items-center justify-between text-gray-400 text-xs">
            <span>Total Realized P&L</span>
            <TrendingUp className="w-4 h-4 text-blue-400" />
          </div>
          <div
            className={`text-2xl font-bold font-mono ${
              (data?.realized_pnl || 0) >= 0 ? 'text-emerald-400' : 'text-rose-400'
            }`}
          >
            {(data?.realized_pnl || 0) >= 0 ? '+' : ''}
            ₹{Number(data?.realized_pnl || 0).toFixed(2)}
          </div>
          <div className="text-[11px] text-gray-400">
            Net cumulative return on virtual balance
          </div>
        </div>

        <div className="p-5 rounded-xl bg-[#151922] border border-[#2A3040] space-y-2">
          <div className="flex items-center justify-between text-gray-400 text-xs">
            <span>Brokerage & Charges</span>
            <ShieldCheck className="w-4 h-4 text-amber-400" />
          </div>
          <div className="text-2xl font-bold font-mono text-gray-300">
            ₹{Number(data?.total_brokerage_paid || 0).toFixed(2)}
          </div>
          <div className="text-[11px] text-gray-400">
            Simulated turnover fees & statutory charges
          </div>
        </div>

        <div className="p-5 rounded-xl bg-[#151922] border border-[#2A3040] space-y-2">
          <div className="flex items-center justify-between text-gray-400 text-xs">
            <span>Backtest Simulations</span>
            <BarChart3 className="w-4 h-4 text-indigo-400" />
          </div>
          <div className="text-2xl font-bold font-mono text-white">
            {data?.total_backtest_runs || 0} Runs
          </div>
          <div className="text-[11px] text-gray-400">
            Historical Parquet evaluations completed
          </div>
        </div>

      </div>

      {/* Trade Outcome Visualization */}
      <div className="p-6 rounded-xl bg-[#151922] border border-[#2A3040] space-y-4">
        <h3 className="text-xs font-bold text-gray-300 uppercase tracking-wider">
          Trade Distribution Breakdown
        </h3>

        <div className="space-y-3">
          <div className="flex justify-between text-xs font-mono">
            <span className="text-emerald-400 font-semibold">
              Winning Trades: {data?.winning_trades || 0}
            </span>
            <span className="text-rose-400 font-semibold">
              Losing Trades: {data?.losing_trades || 0}
            </span>
          </div>

          <div className="h-4 w-full bg-[#0B0E14] rounded-full overflow-hidden flex border border-[#2A3040]">
            <div
              style={{ width: `${data?.win_rate_pct || 50}%` }}
              className="bg-emerald-500 h-full transition-all"
            />
            <div
              style={{ width: `${100 - (data?.win_rate_pct || 50)}%` }}
              className="bg-rose-500 h-full transition-all"
            />
          </div>
        </div>
      </div>

    </div>
  );
}
