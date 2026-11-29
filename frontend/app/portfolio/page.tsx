'use client';

import React, { useState, useEffect } from 'react';
import { 
  Wallet, TrendingUp, TrendingDown, RefreshCw, 
  RotateCcw, ShieldAlert, CheckCircle2, AlertTriangle, Layers 
} from 'lucide-react';
import { api, getAuthToken } from '@/lib/api';

export default function PortfolioPage() {
  const [portfolio, setPortfolio] = useState<any>(null);
  const [orders, setOrders] = useState<any[]>([]);
  const [trades, setTrades] = useState<any[]>([]);
  const [loading, setLoading] = useState(false);
  const [resetConfirm, setResetConfirm] = useState(false);
  const [resetting, setResetting] = useState(false);

  useEffect(() => {
    fetchPortfolio();
  }, []);

  const fetchPortfolio = () => {
    if (getAuthToken()) {
      setLoading(true);
      api.getPortfolio()
        .then(setPortfolio)
        .catch((e) => console.error(e))
        .finally(() => setLoading(false));

      api.getOrders().then(setOrders).catch(() => {});
      api.getTrades().then(setTrades).catch(() => {});
    }
  };

  const handleResetCapital = async () => {
    setResetting(true);
    try {
      await api.resetPortfolio();
      setResetConfirm(false);
      fetchPortfolio();
    } catch (e) {
      console.error(e);
    } finally {
      setResetting(false);
    }
  };

  const isNetPositive = (portfolio?.net_pnl || 0) >= 0;

  return (
    <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 py-6 space-y-6">
      
      {/* Header */}
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4 pb-4 border-b border-[#2A3040]">
        <div>
          <h1 className="text-2xl font-bold text-white flex items-center space-x-2">
            <Wallet className="w-6 h-6 text-emerald-400" />
            <span>Virtual Portfolio & Holdings</span>
          </h1>
          <p className="text-xs text-gray-400 mt-1">
            Simulated capital balance, margin utilization, and real-time mark-to-market positions.
          </p>
        </div>

        <div className="flex items-center space-x-3">
          <button
            onClick={() => setResetConfirm(true)}
            className="px-3 py-1.5 rounded-lg bg-[#1E2430] hover:bg-[#2A3040] text-gray-300 text-xs font-semibold flex items-center space-x-1.5 transition border border-[#2A3040]"
          >
            <RotateCcw className="w-3.5 h-3.5 text-amber-400" />
            <span>Reset Virtual Capital</span>
          </button>
        </div>
      </div>

      {/* Confirmation Modal */}
      {resetConfirm && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/70 backdrop-blur-sm">
          <div className="max-w-sm w-full bg-[#151922] border border-[#2A3040] rounded-xl p-5 space-y-4">
            <div className="flex items-center space-x-2 text-amber-400">
              <AlertTriangle className="w-5 h-5 shrink-0" />
              <h3 className="font-bold text-sm text-white">Reset Virtual Capital?</h3>
            </div>
            <p className="text-xs text-gray-400 leading-relaxed">
              This will reset your available balance to the initial ₹10,00,000 and close any open simulated positions.
            </p>
            <div className="flex justify-end space-x-2 pt-2">
              <button
                onClick={() => setResetConfirm(false)}
                className="px-3 py-1.5 rounded-md bg-[#1E2430] text-gray-300 text-xs font-semibold"
              >
                Cancel
              </button>
              <button
                onClick={handleResetCapital}
                disabled={resetting}
                className="px-3 py-1.5 rounded-md bg-rose-600 hover:bg-rose-700 text-white text-xs font-semibold"
              >
                {resetting ? 'Resetting...' : 'Confirm Reset'}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Portfolio Balance Cards */}
      <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-3">
        
        <div className="p-4 rounded-xl bg-[#151922] border border-[#2A3040]">
          <div className="text-[10px] text-gray-400 uppercase tracking-wider">Initial Capital</div>
          <div className="text-base sm:text-lg font-bold font-mono text-white mt-1">
            ₹{Number(portfolio?.initial_capital || 1000000).toLocaleString('en-IN')}
          </div>
        </div>

        <div className="p-4 rounded-xl bg-[#151922] border border-[#2A3040]">
          <div className="text-[10px] text-gray-400 uppercase tracking-wider">Available Cash</div>
          <div className="text-base sm:text-lg font-bold font-mono text-emerald-400 mt-1">
            ₹{Number(portfolio?.available_cash || 0).toLocaleString('en-IN', { maximumFractionDigits: 2 })}
          </div>
        </div>

        <div className="p-4 rounded-xl bg-[#151922] border border-[#2A3040]">
          <div className="text-[10px] text-gray-400 uppercase tracking-wider">Invested Value</div>
          <div className="text-base sm:text-lg font-bold font-mono text-blue-400 mt-1">
            ₹{Number(portfolio?.invested_amount || 0).toLocaleString('en-IN', { maximumFractionDigits: 2 })}
          </div>
        </div>

        <div className="p-4 rounded-xl bg-[#151922] border border-[#2A3040]">
          <div className="text-[10px] text-gray-400 uppercase tracking-wider">Total Equity</div>
          <div className="text-base sm:text-lg font-bold font-mono text-white mt-1">
            ₹{Number(portfolio?.total_equity || 0).toLocaleString('en-IN', { maximumFractionDigits: 2 })}
          </div>
        </div>

        <div className="p-4 rounded-xl bg-[#151922] border border-[#2A3040]">
          <div className="text-[10px] text-gray-400 uppercase tracking-wider">Realized P&L</div>
          <div
            className={`text-base sm:text-lg font-bold font-mono mt-1 ${
              (portfolio?.realized_pnl || 0) >= 0 ? 'text-emerald-400' : 'text-rose-400'
            }`}
          >
            {(portfolio?.realized_pnl || 0) >= 0 ? '+' : ''}
            ₹{Number(portfolio?.realized_pnl || 0).toFixed(2)}
          </div>
        </div>

        <div className="p-4 rounded-xl bg-[#151922] border border-[#2A3040]">
          <div className="text-[10px] text-gray-400 uppercase tracking-wider">Net Total P&L</div>
          <div
            className={`text-base sm:text-lg font-bold font-mono mt-1 ${
              isNetPositive ? 'text-emerald-400' : 'text-rose-400'
            }`}
          >
            {isNetPositive ? '+' : ''}
            ₹{Number(portfolio?.net_pnl || 0).toFixed(2)}
          </div>
        </div>

      </div>

      {/* Holdings & Open Positions */}
      <div className="p-5 rounded-xl bg-[#151922] border border-[#2A3040] space-y-4">
        <h3 className="text-sm font-bold text-white flex items-center space-x-2">
          <Layers className="w-4 h-4 text-blue-400" />
          <span>Active Holdings ({portfolio?.positions?.length || 0})</span>
        </h3>

        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs font-mono">
            <thead>
              <tr className="text-gray-400 border-b border-[#2A3040]">
                <th className="pb-3">Instrument</th>
                <th className="pb-3">Quantity</th>
                <th className="pb-3">Avg Buy Price</th>
                <th className="pb-3">Current LTP</th>
                <th className="pb-3">Current Value</th>
                <th className="pb-3">Unrealized P&L</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[#1E2430]">
              {portfolio?.positions?.length ? (
                portfolio.positions.map((p: any) => {
                  const isProfitable = p.unrealized_pnl >= 0;
                  const currentVal = p.quantity * p.current_price;
                  return (
                    <tr key={p.id} className="hover:bg-[#1E2430]/50 transition">
                      <td className="py-3 text-white font-bold">{p.symbol}</td>
                      <td className="py-3 text-gray-200">{p.quantity}</td>
                      <td className="py-3 text-gray-200">₹{p.average_buy_price.toFixed(2)}</td>
                      <td className="py-3 text-gray-200">₹{p.current_price.toFixed(2)}</td>
                      <td className="py-3 text-gray-200">₹{currentVal.toFixed(2)}</td>
                      <td className={`py-3 font-bold ${isProfitable ? 'text-emerald-400' : 'text-rose-400'}`}>
                        {isProfitable ? '+' : ''}₹{p.unrealized_pnl.toFixed(2)}
                      </td>
                    </tr>
                  );
                })
              ) : (
                <tr>
                  <td colSpan={6} className="py-6 text-center text-gray-500 font-sans">
                    No active positions held. Head to the Terminal to place simulated paper trades.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>

    </div>
  );
}
