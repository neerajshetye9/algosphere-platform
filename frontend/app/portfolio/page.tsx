'use client';

import React, { useState, useEffect } from 'react';
import {
  Wallet, RotateCcw, AlertTriangle, Layers, PlusCircle, MinusCircle, Sliders, CheckCircle2
} from 'lucide-react';
import { api, getAuthToken } from '@/lib/api';

export default function PortfolioPage() {
  const [portfolio, setPortfolio] = useState<any>(null);
  const [tradeSummary, setTradeSummary] = useState<any>(null);
  const [fundHistory, setFundHistory] = useState<any[]>([]);
  const [fundAmount, setFundAmount] = useState<string>('100000');
  const [fundNote, setFundNote] = useState<string>('');
  const [fundBusy, setFundBusy] = useState(false);
  const [fundMsg, setFundMsg] = useState<string | null>(null);
  const [fundErr, setFundErr] = useState<string | null>(null);

  // User Variable Brokerage Config (Statutory taxes remain locked to Indian laws)
  const [brokerageMode, setBrokerageMode] = useState<'ZERODHA_STANDARD' | 'CUSTOM'>('ZERODHA_STANDARD');
  const [customFlat, setCustomFlat] = useState<number>(20);
  const [customPct, setCustomPct] = useState<number>(0.03);
  const [customDeliveryFlat, setCustomDeliveryFlat] = useState<number>(0);
  const [customDeliveryPct, setCustomDeliveryPct] = useState<number>(0);
  const [customOptionsFlat, setCustomOptionsFlat] = useState<number>(20);
  const [savingBrok, setSavingBrok] = useState(false);
  const [brokSaved, setBrokSaved] = useState(false);

  const [resetConfirm, setResetConfirm] = useState(false);
  const [resetting, setResetting] = useState(false);

  const fetchPortfolio = () => {
    if (!getAuthToken()) return;
    api.getPortfolio().then(setPortfolio).catch(() => {});
    api.getTradeSummary().then(setTradeSummary).catch(() => {});
    api.getFundHistory().then(setFundHistory).catch(() => {});
    api.getMe()
      .then((me) => {
        setBrokerageMode((me.brokerage_mode || 'ZERODHA_STANDARD') as any);
        setCustomFlat(me.custom_brokerage_flat ?? 20);
        setCustomPct(me.custom_brokerage_pct ?? 0.03);
        setCustomDeliveryFlat(me.custom_delivery_flat ?? 0);
        setCustomDeliveryPct(me.custom_delivery_pct ?? 0);
        setCustomOptionsFlat(me.custom_options_flat ?? 20);
      })
      .catch(() => {});
  };

  useEffect(() => {
    fetchPortfolio();
  }, []);

  const handleAdjustFunds = async (action: 'DEPOSIT' | 'WITHDRAW') => {
    const amt = parseFloat(fundAmount);
    if (!amt || amt <= 0) {
      setFundErr('Enter a valid positive amount.');
      return;
    }
    setFundBusy(true);
    setFundErr(null);
    setFundMsg(null);
    try {
      const updated = await api.adjustFunds(action, amt, fundNote);
      setPortfolio(updated);
      setFundNote('');
      setFundMsg(
        action === 'DEPOSIT'
          ? `Added ₹${amt.toLocaleString('en-IN')} virtual cash.`
          : `Withdrew ₹${amt.toLocaleString('en-IN')} virtual cash.`
      );
      api.getFundHistory().then(setFundHistory).catch(() => {});
    } catch (e: any) {
      setFundErr(e.message || 'Fund adjustment failed');
    } finally {
      setFundBusy(false);
    }
  };

  const handleSaveBrokerage = async (e: React.FormEvent) => {
    e.preventDefault();
    setSavingBrok(true);
    setBrokSaved(false);
    try {
      await api.updatePreferences({
        brokerage_mode: brokerageMode,
        custom_brokerage_flat: customFlat,
        custom_brokerage_pct: customPct,
        custom_delivery_flat: customDeliveryFlat,
        custom_delivery_pct: customDeliveryPct,
        custom_options_flat: customOptionsFlat,
      });
      setBrokSaved(true);
      setTimeout(() => setBrokSaved(false), 2500);
    } finally {
      setSavingBrok(false);
    }
  };

  const handleResetCapital = async () => {
    setResetting(true);
    try {
      await api.resetPortfolio();
      setResetConfirm(false);
      fetchPortfolio();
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
            <span>Virtual Wallet, Holdings & Brokerage Config</span>
          </h1>
          <p className="text-xs text-gray-400 mt-1">
            Add or withdraw virtual capital anytime, manage multi-product positions, and customize variable brokerage fees.
          </p>
        </div>

        <button
          onClick={() => setResetConfirm(true)}
          className="px-3 py-1.5 rounded-lg bg-[#1E2430] hover:bg-[#2A3040] text-gray-300 text-xs font-semibold flex items-center space-x-1.5 transition border border-[#2A3040]"
        >
          <RotateCcw className="w-3.5 h-3.5 text-amber-400" />
          <span>Reset Portfolio to ₹10L</span>
        </button>
      </div>

      {resetConfirm && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/70 backdrop-blur-sm">
          <div className="max-w-sm w-full bg-[#151922] border border-[#2A3040] rounded-xl p-5 space-y-4">
            <div className="flex items-center space-x-2 text-amber-400">
              <AlertTriangle className="w-5 h-5 shrink-0" />
              <h3 className="font-bold text-sm text-white">Reset Virtual Capital?</h3>
            </div>
            <p className="text-xs text-gray-400 leading-relaxed">
              This will reset your available balance to ₹10,00,000, cancel pending orders, and clear open positions.
            </p>
            <div className="flex justify-end space-x-2 pt-2">
              <button onClick={() => setResetConfirm(false)} className="px-3 py-1.5 rounded-md bg-[#1E2430] text-gray-300 text-xs font-semibold">
                Cancel
              </button>
              <button onClick={handleResetCapital} disabled={resetting} className="px-3 py-1.5 rounded-md bg-rose-600 hover:bg-rose-700 text-white text-xs font-semibold">
                {resetting ? 'Resetting...' : 'Confirm Reset'}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Balance Cards */}
      <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-3">
        <div className="p-4 rounded-xl bg-[#151922] border border-[#2A3040]">
          <div className="text-[10px] text-gray-400 uppercase tracking-wider">Net Capital Basis</div>
          <div className="text-base sm:text-lg font-bold font-mono text-white mt-1">
            ₹{Number(portfolio?.initial_capital || 0).toLocaleString('en-IN')}
          </div>
        </div>

        <div className="p-4 rounded-xl bg-[#151922] border border-[#2A3040]">
          <div className="text-[10px] text-gray-400 uppercase tracking-wider">Available Cash</div>
          <div className="text-base sm:text-lg font-bold font-mono text-emerald-400 mt-1">
            ₹{Number(portfolio?.available_cash || 0).toLocaleString('en-IN', { maximumFractionDigits: 2 })}
          </div>
        </div>

        <div className="p-4 rounded-xl bg-[#151922] border border-[#2A3040]">
          <div className="text-[10px] text-gray-400 uppercase tracking-wider">Gross Exposure</div>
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
          <div className="text-[10px] text-gray-400 uppercase tracking-wider">Realized P&L (Net)</div>
          <div className={`text-base sm:text-lg font-bold font-mono mt-1 ${(portfolio?.realized_pnl || 0) >= 0 ? 'text-emerald-400' : 'text-rose-400'}`}>
            {(portfolio?.realized_pnl || 0) >= 0 ? '+' : ''}₹{Number(portfolio?.realized_pnl || 0).toFixed(2)}
          </div>
        </div>

        <div className="p-4 rounded-xl bg-[#151922] border border-[#2A3040]">
          <div className="text-[10px] text-gray-400 uppercase tracking-wider">Net Total P&L</div>
          <div className={`text-base sm:text-lg font-bold font-mono mt-1 ${isNetPositive ? 'text-emerald-400' : 'text-rose-400'}`}>
            {isNetPositive ? '+' : ''}₹{Number(portfolio?.net_pnl || 0).toFixed(2)}
          </div>
        </div>
      </div>

      {/* Variable Cash Wallet + Brokerage Settings */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        {/* Variable Virtual Cash Panel */}
        <div className="p-5 rounded-xl bg-[#151922] border border-[#2A3040] space-y-4">
          <h3 className="text-sm font-bold text-white flex items-center gap-2">
            <Wallet className="w-4 h-4 text-emerald-400" />
            <span>Add or Withdraw Virtual Cash</span>
          </h3>

          {fundErr && <div className="p-2.5 rounded bg-rose-500/10 border border-rose-500/30 text-xs text-rose-300">{fundErr}</div>}
          {fundMsg && <div className="p-2.5 rounded bg-emerald-500/10 border border-emerald-500/30 text-xs text-emerald-300">{fundMsg}</div>}

          <div className="flex flex-wrap gap-2">
            {[25000, 100000, 500000, 1000000].map((preset) => (
              <button
                key={preset}
                type="button"
                onClick={() => setFundAmount(String(preset))}
                className="px-2.5 py-1 rounded border border-[#2A3040] bg-[#0B0E14] text-xs font-mono text-gray-300 hover:border-blue-500 hover:text-white"
              >
                ₹{preset.toLocaleString('en-IN')}
              </button>
            ))}
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <div>
              <label className="block text-xs text-gray-400 mb-1">Amount (₹)</label>
              <input
                type="number"
                min="1"
                step="1"
                value={fundAmount}
                onChange={(e) => setFundAmount(e.target.value)}
                className="w-full bg-[#0B0E14] border border-[#2A3040] rounded-lg px-3 py-2 text-sm text-white font-mono focus:outline-none focus:border-blue-500"
              />
            </div>
            <div>
              <label className="block text-xs text-gray-400 mb-1">Note (optional)</label>
              <input
                type="text"
                placeholder="e.g. Margin top-up"
                value={fundNote}
                onChange={(e) => setFundNote(e.target.value)}
                className="w-full bg-[#0B0E14] border border-[#2A3040] rounded-lg px-3 py-2 text-sm text-white focus:outline-none focus:border-blue-500"
              />
            </div>
          </div>

          <div className="grid grid-cols-2 gap-3">
            <button
              type="button"
              disabled={fundBusy}
              onClick={() => void handleAdjustFunds('DEPOSIT')}
              className="py-2 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white text-xs font-bold flex items-center justify-center gap-1.5 disabled:opacity-50"
            >
              <PlusCircle className="w-4 h-4" /> Add Virtual Cash
            </button>
            <button
              type="button"
              disabled={fundBusy}
              onClick={() => void handleAdjustFunds('WITHDRAW')}
              className="py-2 rounded-lg bg-rose-600 hover:bg-rose-500 text-white text-xs font-bold flex items-center justify-center gap-1.5 disabled:opacity-50"
            >
              <MinusCircle className="w-4 h-4" /> Withdraw Virtual Cash
            </button>
          </div>
        </div>

        {/* Variable Brokerage Preferences Panel */}
        <form onSubmit={handleSaveBrokerage} className="p-5 rounded-xl bg-[#151922] border border-[#2A3040] space-y-4">
          <div className="flex items-center justify-between">
            <h3 className="text-sm font-bold text-white flex items-center gap-2">
              <Sliders className="w-4 h-4 text-blue-400" />
              <span>Variable Brokerage Configuration</span>
            </h3>
            {brokSaved && (
              <span className="text-xs text-emerald-400 flex items-center gap-1">
                <CheckCircle2 className="w-3.5 h-3.5" /> Saved
              </span>
            )}
          </div>

          <p className="text-[11px] text-gray-400">
            Customize brokerage per executed order. Indian statutory taxes (STT/CTT, NSE/BSE/MCX Txn, SEBI ₹10/Cr, Stamp Duty, 18% GST) are strictly locked to real market rates.
          </p>

          <div className="grid grid-cols-2 gap-2">
            {(['ZERODHA_STANDARD', 'CUSTOM'] as const).map((m) => (
              <button
                key={m}
                type="button"
                onClick={() => setBrokerageMode(m)}
                className={`py-2 px-3 rounded-lg border text-xs font-semibold ${
                  brokerageMode === m
                    ? 'border-blue-500 bg-blue-500/15 text-blue-300'
                    : 'border-[#2A3040] bg-[#0B0E14] text-gray-400'
                }`}
              >
                {m === 'ZERODHA_STANDARD' ? 'Zerodha Standard' : 'Custom Brokerage'}
              </button>
            ))}
          </div>

          {brokerageMode === 'CUSTOM' && (
            <div className="grid grid-cols-2 sm:grid-cols-3 gap-2.5 text-xs">
              <div>
                <label className="block text-[11px] text-gray-400 mb-1">Intraday/Fut Flat (₹)</label>
                <input type="number" step="1" min="0" value={customFlat} onChange={(e) => setCustomFlat(parseFloat(e.target.value) || 0)} className="w-full bg-[#0B0E14] border border-[#2A3040] rounded px-2.5 py-1.5 font-mono text-white" />
              </div>
              <div>
                <label className="block text-[11px] text-gray-400 mb-1">Intraday/Fut % Cap</label>
                <input type="number" step="0.01" min="0" value={customPct} onChange={(e) => setCustomPct(parseFloat(e.target.value) || 0)} className="w-full bg-[#0B0E14] border border-[#2A3040] rounded px-2.5 py-1.5 font-mono text-white" />
              </div>
              <div>
                <label className="block text-[11px] text-gray-400 mb-1">Options Flat (₹)</label>
                <input type="number" step="1" min="0" value={customOptionsFlat} onChange={(e) => setCustomOptionsFlat(parseFloat(e.target.value) || 0)} className="w-full bg-[#0B0E14] border border-[#2A3040] rounded px-2.5 py-1.5 font-mono text-white" />
              </div>
              <div>
                <label className="block text-[11px] text-gray-400 mb-1">Delivery Flat (₹)</label>
                <input type="number" step="1" min="0" value={customDeliveryFlat} onChange={(e) => setCustomDeliveryFlat(parseFloat(e.target.value) || 0)} className="w-full bg-[#0B0E14] border border-[#2A3040] rounded px-2.5 py-1.5 font-mono text-white" />
              </div>
              <div>
                <label className="block text-[11px] text-gray-400 mb-1">Delivery %</label>
                <input type="number" step="0.01" min="0" value={customDeliveryPct} onChange={(e) => setCustomDeliveryPct(parseFloat(e.target.value) || 0)} className="w-full bg-[#0B0E14] border border-[#2A3040] rounded px-2.5 py-1.5 font-mono text-white" />
              </div>
            </div>
          )}

          <button type="submit" disabled={savingBrok} className="w-full py-2 rounded-lg bg-blue-600 hover:bg-blue-500 text-white text-xs font-bold">
            {savingBrok ? 'Saving...' : 'Save Brokerage Profile'}
          </button>
        </form>
      </div>

      {/* Holdings & Open Positions */}
      <div className="p-5 rounded-xl bg-[#151922] border border-[#2A3040] space-y-4">
        <h3 className="text-sm font-bold text-white flex items-center space-x-2">
          <Layers className="w-4 h-4 text-blue-400" />
          <span>Active Positions ({portfolio?.positions?.length || 0})</span>
        </h3>

        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs font-mono">
            <thead>
              <tr className="text-gray-400 border-b border-[#2A3040]">
                <th className="pb-3">Instrument</th>
                <th className="pb-3">Product</th>
                <th className="pb-3">Quantity</th>
                <th className="pb-3">Avg Price</th>
                <th className="pb-3">Current LTP</th>
                <th className="pb-3">Margin Blocked</th>
                <th className="pb-3">Unrealized P&L</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[#1E2430]">
              {portfolio?.positions?.length ? (
                portfolio.positions.map((p: any) => {
                  const isProfitable = p.unrealized_pnl >= 0;
                  return (
                    <tr key={p.id} className="hover:bg-[#1E2430]/50 transition">
                      <td className="py-3 text-white font-bold">{p.symbol}</td>
                      <td className="py-3 text-blue-300">{p.product_type || 'CNC'}</td>
                      <td className={`py-3 font-bold ${p.quantity > 0 ? 'text-emerald-400' : 'text-rose-400'}`}>
                        {p.quantity > 0 ? `+${p.quantity}` : p.quantity}
                      </td>
                      <td className="py-3 text-gray-200">₹{p.average_buy_price.toFixed(2)}</td>
                      <td className="py-3 text-gray-200">₹{p.current_price.toFixed(2)}</td>
                      <td className="py-3 text-gray-300">₹{Number(p.margin_blocked || 0).toFixed(2)}</td>
                      <td className={`py-3 font-bold ${isProfitable ? 'text-emerald-400' : 'text-rose-400'}`}>
                        {isProfitable ? '+' : ''}₹{p.unrealized_pnl.toFixed(2)}
                      </td>
                    </tr>
                  );
                })
              ) : (
                <tr>
                  <td colSpan={7} className="py-6 text-center text-gray-500 font-sans">
                    No active positions held. Head to the Terminal to place simulated paper trades.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>

      {/* Closed Trades P&L & Itemized Zerodha Brokerage + Tax Ledger */}
      <div className="p-5 rounded-xl bg-[#151922] border border-[#2A3040] space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="text-sm font-bold text-white flex items-center space-x-2">
            <Layers className="w-4 h-4 text-emerald-400" />
            <span>Closed Trades & Realized P&L ({tradeSummary?.closed_trades?.length || 0})</span>
          </h3>
          {tradeSummary?.totals && (
            <div className="flex flex-wrap gap-3 font-mono text-[11px]">
              <span className="text-gray-400">Gross: <strong className={tradeSummary.totals.gross_realized_pnl >= 0 ? 'text-emerald-400' : 'text-rose-400'}>₹{Number(tradeSummary.totals.gross_realized_pnl || 0).toFixed(2)}</strong></span>
              <span className="text-gray-400">Brok: <strong className="text-amber-300">₹{Number(tradeSummary.totals.total_brokerage || 0).toFixed(2)}</strong></span>
              <span className="text-gray-400">Taxes: <strong className="text-amber-300">₹{Number(tradeSummary.totals.total_taxes || 0).toFixed(2)}</strong></span>
              <span className="text-gray-400">Net P&L: <strong className={tradeSummary.totals.net_realized_pnl >= 0 ? 'text-emerald-400' : 'text-rose-400'}>₹{Number(tradeSummary.totals.net_realized_pnl || 0).toFixed(2)}</strong></span>
            </div>
          )}
        </div>

        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs font-mono">
            <thead>
              <tr className="text-gray-400 border-b border-[#2A3040]">
                <th className="pb-3">Instrument</th>
                <th className="pb-3">Prod / Dir</th>
                <th className="pb-3">Qty</th>
                <th className="pb-3">Bought Price & Time</th>
                <th className="pb-3">Sold Price & Time</th>
                <th className="pb-3">Gross P&L</th>
                <th className="pb-3">Brokerage & Taxes</th>
                <th className="pb-3">Net P&L</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[#1E2430]">
              {tradeSummary?.closed_trades?.length ? (
                tradeSummary.closed_trades.map((ct: any, idx: number) => {
                  const cb = ct.charge_breakdown || {};
                  return (
                    <tr key={`${ct.symbol}-${idx}`} className="hover:bg-[#1E2430]/50 transition">
                      <td className="py-3 text-white font-bold">{ct.symbol}</td>
                      <td className="py-3 text-blue-300">{ct.product_type} · {ct.direction}</td>
                      <td className="py-3 text-gray-200">{ct.quantity}</td>
                      <td className="py-3 text-emerald-300">
                        <div>₹{Number(ct.buy_price).toFixed(2)}</div>
                        <div className="text-[10px] text-gray-500">{ct.buy_time ? new Date(ct.buy_time).toLocaleString() : ''}</div>
                      </td>
                      <td className="py-3 text-rose-300">
                        <div>₹{Number(ct.sell_price).toFixed(2)}</div>
                        <div className="text-[10px] text-gray-500">{ct.sell_time ? new Date(ct.sell_time).toLocaleString() : ''}</div>
                      </td>
                      <td className={`py-3 font-semibold ${ct.gross_pnl >= 0 ? 'text-emerald-400' : 'text-rose-400'}`}>
                        {ct.gross_pnl >= 0 ? '+' : ''}₹{Number(ct.gross_pnl).toFixed(2)}
                      </td>
                      <td className="py-3 text-amber-300">
                        <div>-₹{Number(ct.total_charges).toFixed(2)}</div>
                        <div className="text-[10px] text-gray-400">
                          B:₹{Number(cb.brokerage || 0).toFixed(2)} · STT:₹{Number(cb.stt_ctt || 0).toFixed(2)} · Txn:₹{Number(cb.exchange_txn || 0).toFixed(2)} · Stamp:₹{Number(cb.stamp_duty || 0).toFixed(2)} · GST:₹{Number(cb.gst || 0).toFixed(2)}
                        </div>
                      </td>
                      <td className={`py-3 font-bold ${ct.net_pnl >= 0 ? 'text-emerald-400' : 'text-rose-400'}`}>
                        {ct.net_pnl >= 0 ? '+' : ''}₹{Number(ct.net_pnl).toFixed(2)}
                      </td>
                    </tr>
                  );
                })
              ) : (
                <tr>
                  <td colSpan={8} className="py-6 text-center text-gray-500 font-sans">
                    No closed trades yet. Open and close a simulated position to see full buy/sell prices, brokerage & taxes, and net P&L.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>

      {/* Virtual Wallet Ledger */}
      <div className="p-5 rounded-xl bg-[#151922] border border-[#2A3040] space-y-3">
        <h3 className="text-sm font-bold text-white">Virtual Cash Ledger</h3>
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs font-mono">
            <thead>
              <tr className="text-gray-400 border-b border-[#2A3040]">
                <th className="pb-2">Time</th>
                <th className="pb-2">Action</th>
                <th className="pb-2">Amount</th>
                <th className="pb-2">Balance After</th>
                <th className="pb-2">Note</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[#1E2430]">
              {fundHistory.length ? (
                fundHistory.map((tx) => (
                  <tr key={tx.id}>
                    <td className="py-2 text-gray-400">{new Date(tx.created_at).toLocaleString()}</td>
                    <td className={`py-2 font-bold ${tx.action === 'DEPOSIT' ? 'text-emerald-400' : tx.action === 'WITHDRAW' ? 'text-rose-400' : 'text-amber-300'}`}>{tx.action}</td>
                    <td className="py-2 text-white">₹{Number(tx.amount).toLocaleString('en-IN')}</td>
                    <td className="py-2 text-gray-300">₹{Number(tx.balance_after).toLocaleString('en-IN')}</td>
                    <td className="py-2 font-sans text-gray-400">{tx.note}</td>
                  </tr>
                ))
              ) : (
                <tr>
                  <td colSpan={5} className="py-4 text-center font-sans text-gray-500">No deposits or withdrawals recorded yet.</td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
