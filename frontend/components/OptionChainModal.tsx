'use client';

import React, { useEffect, useState } from 'react';
import { X, RefreshCw, Layers, ArrowUpRight, ArrowDownRight, BarChart2 } from 'lucide-react';
import { api } from '@/lib/api';

interface OptionChainModalProps {
  isOpen: boolean;
  onClose: () => void;
  defaultUnderlyingKey?: string;
  onSelectContract: (contract: {
    symbol: string;
    instrument_key: string;
    exchange: string;
    segment: string;
    instrument_type: string;
    lot_size: number;
    ltp?: number;
    action: 'CHART' | 'BUY' | 'SELL';
  }) => void;
}

const UNDERLYING_PRESETS = [
  { label: 'NIFTY 50', key: 'NSE_INDEX|Nifty 50', exchange: 'NSE' },
  { label: 'BANK NIFTY', key: 'NSE_INDEX|Nifty Bank', exchange: 'NSE' },
  { label: 'FINNIFTY', key: 'NSE_INDEX|Nifty Fin Service', exchange: 'NSE' },
  { label: 'SENSEX', key: 'BSE_INDEX|SENSEX', exchange: 'BSE' },
  { label: 'RELIANCE', key: 'NSE_EQ|INE002A01018', exchange: 'NSE' },
];

export default function OptionChainModal({
  isOpen,
  onClose,
  defaultUnderlyingKey = 'NSE_INDEX|Nifty 50',
  onSelectContract,
}: OptionChainModalProps) {
  const [underlyingKey, setUnderlyingKey] = useState(defaultUnderlyingKey);
  const [expiries, setExpiries] = useState<string[]>([]);
  const [selectedExpiry, setSelectedExpiry] = useState<string>('current_week');
  const [chain, setChain] = useState<any>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!isOpen) return;
    setError(null);
    api.getUpstoxOptionContracts(underlyingKey)
      .then((res) => {
        if (Array.isArray(res?.expiries) && res.expiries.length > 0) {
          setExpiries(res.expiries);
          setSelectedExpiry(res.expiries[0]);
        }
      })
      .catch(() => {
        setExpiries([]);
        setSelectedExpiry('current_week');
      });
  }, [isOpen, underlyingKey]);

  const fetchChain = async () => {
    if (!isOpen) return;
    setLoading(true);
    setError(null);
    try {
      const res = await api.getUpstoxOptionChain(underlyingKey, selectedExpiry);
      setChain(res);
    } catch (err: any) {
      setError(err.message || 'Could not load Upstox option chain. Ensure UPSTOX_ACCESS_TOKEN is configured.');
      setChain(null);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    if (isOpen) void fetchChain();
  }, [isOpen, underlyingKey, selectedExpiry]);

  if (!isOpen) return null;

  const isBse = underlyingKey.startsWith('BSE_');
  const segment = isBse ? 'BSE_FO' : 'NSE_FO';
  const exchange = isBse ? 'BSE' : 'NSE';

  const handleAction = (opt: any, optType: 'CE' | 'PE', strikePrice: number, action: 'CHART' | 'BUY' | 'SELL') => {
    const instKey = opt?.instrument_key;
    if (!instKey) return;
    const fallbackLot = underlyingKey.includes('Nifty Bank') ? 30 : underlyingKey.includes('Nifty Fin') ? 65 : isBse ? 20 : 65;
    const lotSize = Number(opt?.lot_size || chain?.lot_size || fallbackLot);
    const sym =
      opt?.trading_symbol ||
      `${UNDERLYING_PRESETS.find((u) => u.key === underlyingKey)?.label.replace(/\s+/g, '') || 'OPT'} ${selectedExpiry} ${strikePrice} ${optType}`;
    onSelectContract({
      symbol: sym,
      instrument_key: instKey,
      exchange,
      segment,
      instrument_type: optType,
      lot_size: lotSize,
      ltp: opt?.market_data?.ltp,
      action,
    });
    if (action === 'CHART') onClose();
  };

  const strikes: any[] = chain?.strikes || [];
  const atmIdx = strikes.findIndex((s) => s.is_atm);
  const visibleStrikes =
    atmIdx >= 0 ? strikes.slice(Math.max(0, atmIdx - 12), Math.min(strikes.length, atmIdx + 13)) : strikes.slice(0, 25);

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/80 p-3 backdrop-blur-sm">
      <div className="flex max-h-[90vh] w-full max-w-6xl flex-col overflow-hidden rounded-xl border border-[#2A3040] bg-[#11151d] shadow-2xl">
        {/* Header */}
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[#2A3040] bg-[#0B0E14] px-5 py-3.5">
          <div className="flex items-center gap-3">
            <Layers className="h-5 w-5 text-blue-400" />
            <div>
              <h3 className="text-sm font-bold text-white">Upstox Live Option Chain (ATM / ITM / OTM · OI · Greeks)</h3>
              <p className="text-[11px] text-gray-400">
                Spot: {chain?.underlying_spot_price ? `₹${Number(chain.underlying_spot_price).toFixed(2)}` : '---'} ·
                ATM Strike: {chain?.atm_strike ?? '---'} ·
                PCR: {chain?.pcr ?? '---'}
              </p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <select
              value={underlyingKey}
              onChange={(e) => setUnderlyingKey(e.target.value)}
              className="rounded-md border border-[#2A3040] bg-[#151922] px-2.5 py-1.5 text-xs text-white focus:border-blue-500 focus:outline-none"
            >
              {UNDERLYING_PRESETS.map((u) => (
                <option key={u.key} value={u.key}>
                  {u.label}
                </option>
              ))}
            </select>

            <select
              value={selectedExpiry}
              onChange={(e) => setSelectedExpiry(e.target.value)}
              className="rounded-md border border-[#2A3040] bg-[#151922] px-2.5 py-1.5 text-xs font-mono text-white focus:border-blue-500 focus:outline-none"
            >
              {expiries.length > 0 ? (
                expiries.map((exp) => (
                  <option key={exp} value={exp}>
                    {exp}
                  </option>
                ))
              ) : (
                <>
                  <option value="current_week">current_week</option>
                  <option value="next_week">next_week</option>
                  <option value="current_month">current_month</option>
                </>
              )}
            </select>

            <button
              onClick={() => void fetchChain()}
              disabled={loading}
              className="flex items-center gap-1 rounded-md border border-[#2A3040] bg-[#1E2430] px-2.5 py-1.5 text-xs text-gray-200 hover:bg-[#2A3040]"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${loading ? 'animate-spin' : ''}`} />
              <span>Refresh</span>
            </button>

            <button onClick={onClose} className="rounded-md p-1 text-gray-400 hover:bg-[#1E2430] hover:text-white">
              <X className="h-5 w-5" />
            </button>
          </div>
        </div>

        {/* Body */}
        <div className="flex-1 overflow-auto p-4">
          {error ? (
            <div className="rounded-lg border border-amber-500/30 bg-amber-500/10 p-4 text-xs text-amber-200">
              {error}
            </div>
          ) : loading && !chain ? (
            <div className="py-12 text-center text-xs text-gray-400">Fetching live Upstox Option Chain...</div>
          ) : (
            <table className="w-full text-center font-mono text-[11px]">
              <thead className="sticky top-0 bg-[#0B0E14] text-gray-400">
                <tr className="border-b border-[#2A3040]">
                  <th className="py-2">CE Actions</th>
                  <th className="py-2">CE OI</th>
                  <th className="py-2">CE IV / Δ</th>
                  <th className="py-2">CE LTP</th>
                  <th className="bg-[#182030] py-2 text-blue-300">STRIKE</th>
                  <th className="py-2">PE LTP</th>
                  <th className="py-2">PE IV / Δ</th>
                  <th className="py-2">PE OI</th>
                  <th className="py-2">PE Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#1E2430]">
                {visibleStrikes.map((row) => {
                  const ce = row.call_options;
                  const pe = row.put_options;
                  return (
                    <tr key={row.strike_price} className={row.is_atm ? 'bg-blue-500/15' : 'hover:bg-[#151922]'}>
                      <td className="py-1.5">
                        {ce && (
                          <div className="flex items-center justify-center gap-1">
                            <button onClick={() => handleAction(ce, 'CE', row.strike_price, 'BUY')} className="rounded bg-emerald-600/80 px-1.5 py-0.5 text-[10px] text-white hover:bg-emerald-500">B</button>
                            <button onClick={() => handleAction(ce, 'CE', row.strike_price, 'SELL')} className="rounded bg-rose-600/80 px-1.5 py-0.5 text-[10px] text-white hover:bg-rose-500">S</button>
                            <button onClick={() => handleAction(ce, 'CE', row.strike_price, 'CHART')} title="Open CE Chart" className="rounded bg-[#1E2430] p-0.5 text-gray-300 hover:text-white"><BarChart2 className="h-3 w-3" /></button>
                          </div>
                        )}
                      </td>
                      <td className="py-1.5 text-gray-300">{ce?.market_data?.oi ? Number(ce.market_data.oi).toLocaleString('en-IN') : '-'}</td>
                      <td className="py-1.5 text-gray-400">
                        {ce?.option_greeks?.iv ? `${(ce.option_greeks.iv * 100).toFixed(1)}%` : '-'} / {ce?.option_greeks?.delta ? ce.option_greeks.delta.toFixed(2) : '-'}
                      </td>
                      <td className="py-1.5 font-semibold text-emerald-400">
                        {ce?.market_data?.ltp ? `₹${Number(ce.market_data.ltp).toFixed(2)}` : '-'}
                        {ce?.moneyness && <span className="ml-1 rounded bg-[#1E2430] px-1 text-[9px] text-gray-400">{ce.moneyness}</span>}
                      </td>
                      <td className={`bg-[#182030] py-1.5 font-bold ${row.is_atm ? 'text-amber-300' : 'text-white'}`}>
                        {row.strike_price} {row.is_atm ? '★' : ''}
                      </td>
                      <td className="py-1.5 font-semibold text-rose-400">
                        {pe?.market_data?.ltp ? `₹${Number(pe.market_data.ltp).toFixed(2)}` : '-'}
                        {pe?.moneyness && <span className="ml-1 rounded bg-[#1E2430] px-1 text-[9px] text-gray-400">{pe.moneyness}</span>}
                      </td>
                      <td className="py-1.5 text-gray-400">
                        {pe?.option_greeks?.iv ? `${(pe.option_greeks.iv * 100).toFixed(1)}%` : '-'} / {pe?.option_greeks?.delta ? pe.option_greeks.delta.toFixed(2) : '-'}
                      </td>
                      <td className="py-1.5 text-gray-300">{pe?.market_data?.oi ? Number(pe.market_data.oi).toLocaleString('en-IN') : '-'}</td>
                      <td className="py-1.5">
                        {pe && (
                          <div className="flex items-center justify-center gap-1">
                            <button onClick={() => handleAction(pe, 'PE', row.strike_price, 'BUY')} className="rounded bg-emerald-600/80 px-1.5 py-0.5 text-[10px] text-white hover:bg-emerald-500">B</button>
                            <button onClick={() => handleAction(pe, 'PE', row.strike_price, 'SELL')} className="rounded bg-rose-600/80 px-1.5 py-0.5 text-[10px] text-white hover:bg-rose-500">S</button>
                            <button onClick={() => handleAction(pe, 'PE', row.strike_price, 'CHART')} title="Open PE Chart" className="rounded bg-[#1E2430] p-0.5 text-gray-300 hover:text-white"><BarChart2 className="h-3 w-3" /></button>
                          </div>
                        )}
                      </td>
                    </tr>
                  );
                })}
                {visibleStrikes.length === 0 && (
                  <tr>
                    <td colSpan={9} className="py-8 text-center font-sans text-gray-500">
                      No strikes returned for this expiry.
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          )}
        </div>
      </div>
    </div>
  );
}
