'use client';

import React, { useState, useEffect, useRef } from 'react';
import { X, ShieldAlert, CheckCircle2, AlertTriangle, Info } from 'lucide-react';
import { api } from '@/lib/api';

export interface SelectedInstrumentMeta {
  symbol: string;
  instrument_key?: string;
  exchange?: string;
  segment?: string;
  instrument_type?: string;
  lot_size?: number;
}

interface OrderModalProps {
  isOpen: boolean;
  onClose: () => void;
  symbol: string;
  instrument?: SelectedInstrumentMeta | null;
  lastPrice: number;
  availableCash: number;
  onOrderSuccess: () => void;
  initialSide?: 'BUY' | 'SELL';
  initialOrderType?: 'MARKET' | 'LIMIT' | 'STOP_LOSS';
  initialPrice?: number | null;
  replaySessionId?: string | null;
}

export default function OrderModal({
  isOpen,
  onClose,
  symbol,
  instrument = null,
  lastPrice,
  availableCash,
  onOrderSuccess,
  initialSide = 'BUY',
  initialOrderType = 'MARKET',
  initialPrice = null,
  replaySessionId = null,
}: OrderModalProps) {
  const latestPrice = useRef(lastPrice);
  latestPrice.current = lastPrice;

  const [preview, setPreview] = useState<any>(null);

  const seg = (preview?.segment || instrument?.segment || 'NSE_EQ').toUpperCase();
  const instType = (preview?.instrument_type || instrument?.instrument_type || 'EQ').toUpperCase();
  const exch = (instrument?.exchange || 'NSE').toUpperCase();
  const lotSize = Math.max(1, Number(preview?.lot_size || instrument?.lot_size || 1));
  const isOption =
    ['CE', 'PE', 'OPT', 'OPTIDX', 'OPTSTK', 'OPTFUT'].includes(instType) ||
    /\b(CE|PE)\b/i.test(symbol);
  const isFutures =
    !isOption &&
    (['FUT', 'FUTIDX', 'FUTSTK', 'FUTCOM'].includes(instType) ||
      seg.includes('FO') ||
      /\bFUT\b/i.test(symbol));
  const isDerivative = isOption || isFutures;

  const [side, setSide] = useState<'BUY' | 'SELL'>(initialSide);
  const [productType, setProductType] = useState<'CNC' | 'MIS' | 'NRML'>(isDerivative ? 'NRML' : 'MIS');
  const [orderType, setOrderType] = useState<'MARKET' | 'LIMIT' | 'STOP_LOSS'>(initialOrderType);
  const [lots, setLots] = useState<number>(1);
  const [limitPrice, setLimitPrice] = useState<string>(String(initialPrice || lastPrice || 100));
  const [enableSL, setEnableSL] = useState(false);
  const [enableTP, setEnableTP] = useState(false);
  const [stopLossPrice, setStopLossPrice] = useState<string>('');
  const [stopLossExecution, setStopLossExecution] = useState<'MARKET' | 'LIMIT'>('MARKET');
  const [stopLossLimitPrice, setStopLossLimitPrice] = useState<string>('');
  const [targetPrice, setTargetPrice] = useState<string>('');
  const [targetExecution, setTargetExecution] = useState<'LIMIT' | 'MARKET'>('LIMIT');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [success, setSuccess] = useState(false);
  const [submittedOrder, setSubmittedOrder] = useState<any>(null);

  useEffect(() => {
    if (isOpen) {
      setPreview(null);
      setSide(initialSide);
      setOrderType(initialOrderType);
      setProductType(isDerivative ? 'NRML' : 'MIS');
      setLots(1);
      setLimitPrice((initialPrice || latestPrice.current || 100).toFixed(2));
      setEnableSL(false);
      setEnableTP(false);
      setStopLossPrice('');
      setStopLossExecution('MARKET');
      setStopLossLimitPrice('');
      setTargetPrice('');
      setTargetExecution('LIMIT');
      setError(null);
      setSubmittedOrder(null);
    }
  }, [isOpen, initialSide, initialOrderType, initialPrice, symbol, isDerivative]);

  const quantity = lots * lotSize;
  const parsedLimitPrice = parseFloat(limitPrice);
  const executionPrice =
    orderType === 'MARKET'
      ? lastPrice || 100
      : Number.isFinite(parsedLimitPrice) && parsedLimitPrice > 0
      ? parsedLimitPrice
      : lastPrice || 100;

  // Fetch exact Zerodha statutory tax & margin preview from backend
  useEffect(() => {
    if (!isOpen || executionPrice <= 0 || quantity <= 0) return;
    let cancelled = false;
    const timer = window.setTimeout(() => {
      api.previewOrderCharges({
        symbol,
        instrument_key: instrument?.instrument_key,
        exchange: exch,
        segment: seg,
        product_type: productType,
        instrument_type: instType,
        side,
        quantity,
        price: executionPrice,
        include_dp_charges: productType === 'CNC' && side === 'SELL',
      })
        .then((res) => {
          if (!cancelled) setPreview(res);
        })
        .catch(() => {});
    }, 120);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [isOpen, symbol, instrument?.instrument_key, exch, seg, productType, instType, side, quantity, executionPrice]);

  if (!isOpen) return null;

  const breakdown = preview?.breakdown;
  const requiredMargin = preview?.required_margin ?? executionPrice * quantity;
  const totalCharges = breakdown?.total_charges ?? 0;
  const totalRequired = preview?.total_capital_required ?? requiredMargin + totalCharges;

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setLoading(true);

    try {
      const parsedSl = enableSL && stopLossPrice ? parseFloat(stopLossPrice) : null;
      const parsedSlLim =
        enableSL && stopLossExecution === 'LIMIT' && stopLossLimitPrice
          ? parseFloat(stopLossLimitPrice)
          : null;
      const parsedTp = enableTP && targetPrice ? parseFloat(targetPrice) : null;

      const payload: any = {
        symbol,
        instrument_key: instrument?.instrument_key,
        exchange: exch,
        segment: seg,
        product_type: productType,
        instrument_type: instType,
        lot_size: lotSize,
        side,
        order_type: orderType,
        quantity,
        limit_price: orderType === 'LIMIT' ? executionPrice : null,
        stop_price: orderType === 'STOP_LOSS' ? executionPrice : null,
        stop_loss_price: parsedSl && parsedSl > 0 ? parsedSl : null,
        stop_loss_limit_price: parsedSlLim && parsedSlLim > 0 ? parsedSlLim : null,
        stop_loss_execution: stopLossExecution,
        target_price: parsedTp && parsedTp > 0 ? parsedTp : null,
        target_execution: targetExecution,
        idempotency_key: `order_${Date.now()}_${Math.random().toString(36).substring(7)}`,
      };
      const result = replaySessionId
        ? await api.placeReplayOrder(replaySessionId, payload)
        : await api.placeOrder(payload);

      setSubmittedOrder(result);
      setSuccess(true);
      setTimeout(() => {
        setSuccess(false);
        onOrderSuccess();
        onClose();
      }, 1100);
    } catch (err: any) {
      setError(err.message || 'Failed to place simulated order');
    } finally {
      setLoading(false);
    }
  };

  const productOptions: Array<{ code: 'CNC' | 'MIS' | 'NRML'; label: string }> = isOption
    ? [
        { code: 'NRML', label: side === 'BUY' ? 'NRML (1x Premium)' : 'NRML (Option Write)' },
        { code: 'MIS', label: side === 'BUY' ? 'MIS (1x Intraday)' : 'MIS (Option Write)' },
      ]
    : isFutures
    ? [
        { code: 'NRML', label: 'NRML (Positional 5x)' },
        { code: 'MIS', label: 'MIS (Intraday 5x)' },
      ]
    : [
        { code: 'MIS', label: 'MIS (Intraday 5x)' },
        { code: 'CNC', label: 'CNC (Delivery 1x)' },
      ];

  const marginPolicyNote = isOption
    ? side === 'BUY'
      ? 'Option Buying: 100% Full Premium required (No 5x leverage) · Flat ₹20/order'
      : 'Option Writing (SELL): SPAN + Exposure margin · Flat ₹20/order'
    : isFutures
    ? 'Futures: 20% Margin (5x) · Zerodha Brokerage min(₹20, 0.03%)/order'
    : productType === 'MIS'
    ? 'Equity Intraday: 20% Margin (5x) · Brokerage min(₹20, 0.03%)/order'
    : 'Equity Delivery: 100% Cash (1x) · ₹0 Brokerage (STT 0.1% Buy & Sell)';

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/75 backdrop-blur-sm animate-fadeIn">
      <div className="relative w-full max-w-lg bg-[#151922] border border-[#2A3040] rounded-xl shadow-2xl overflow-hidden max-h-[92vh] flex flex-col">
        {/* Header */}
        <div className="flex items-center justify-between px-5 py-3.5 border-b border-[#2A3040] bg-[#0B0E14]">
          <div className="flex items-center space-x-2">
            <span className="font-bold text-white text-base">{symbol}</span>
            <span className="text-[10px] px-1.5 py-0.5 rounded bg-blue-500/15 text-blue-300 font-mono">
              {seg}
            </span>
            <span className="text-xs px-2 py-0.5 rounded bg-[#2A3040] text-gray-200 font-mono">
              LTP ₹{lastPrice.toFixed(2)}
            </span>
          </div>
          <button onClick={onClose} className="text-gray-400 hover:text-white p-1 rounded-md hover:bg-[#1E2430] transition">
            <X className="w-5 h-5" />
          </button>
        </div>

        {/* Paper Trading Notice */}
        <div className="px-5 py-2 bg-amber-500/10 border-b border-amber-500/20 flex items-center space-x-2 text-amber-300 text-xs">
          <ShieldAlert className="w-4 h-4 shrink-0" />
          <span>
            {replaySessionId
              ? 'Replay paper order · filled against active replay candle'
              : 'Simulated paper order · real Zerodha tax engine · zero broker order API calls'}
          </span>
        </div>

        {success ? (
          <div className="p-8 text-center space-y-3">
            <CheckCircle2 className="w-12 h-12 text-emerald-400 mx-auto animate-bounce" />
            <h4 className="text-base font-bold text-white">
              {submittedOrder?.status === 'PENDING' ? 'Paper Order Pending' : 'Paper Order Filled'}
            </h4>
            <p className="text-xs text-gray-300">
              {productType} · {side} {quantity} {symbol} · {submittedOrder?.status}
              {submittedOrder?.status === 'FILLED'
                ? ` @ ₹${Number(submittedOrder.average_price).toFixed(2)}`
                : ` · Trigger ₹${executionPrice.toFixed(2)}`}
            </p>
            <p className="text-[11px] font-mono text-gray-400">
              Charges & Taxes: ₹{Number(submittedOrder?.charges || totalCharges).toFixed(2)}
            </p>
          </div>
        ) : (
          <form onSubmit={handleSubmit} className="p-5 space-y-3.5 overflow-y-auto">
            {error && (
              <div className="p-3 rounded-lg bg-rose-500/10 border border-rose-500/30 text-rose-300 text-xs flex items-center space-x-2">
                <AlertTriangle className="w-4 h-4 shrink-0" />
                <span>{error}</span>
              </div>
            )}

            {/* BUY / SELL Tabs */}
            <div className="grid grid-cols-2 gap-2 p-1 bg-[#0B0E14] rounded-lg border border-[#2A3040]">
              <button
                type="button"
                onClick={() => setSide('BUY')}
                className={`py-2 rounded-md font-bold text-xs transition ${
                  side === 'BUY' ? 'bg-emerald-600 text-white shadow-md' : 'text-gray-400 hover:text-white'
                }`}
              >
                BUY
              </button>
              <button
                type="button"
                onClick={() => setSide('SELL')}
                className={`py-2 rounded-md font-bold text-xs transition ${
                  side === 'SELL' ? 'bg-rose-600 text-white shadow-md' : 'text-gray-400 hover:text-white'
                }`}
              >
                SELL
              </button>
            </div>

            {/* Product Type + Leverage/Brokerage Rule */}
            <div className="space-y-1">
              <div className="grid grid-cols-2 gap-2">
                {productOptions.map((opt) => (
                  <button
                    key={opt.code}
                    type="button"
                    onClick={() => setProductType(opt.code)}
                    className={`py-1.5 px-2 rounded border text-xs transition ${
                      productType === opt.code
                        ? 'border-blue-500 bg-blue-500/15 text-blue-300 font-semibold'
                        : 'border-[#2A3040] text-gray-400 hover:text-white'
                    }`}
                  >
                    {opt.label}
                  </button>
                ))}
              </div>
              <div className="text-[10px] text-gray-400 font-mono">{marginPolicyNote}</div>
            </div>

            {/* Order Type */}
            <div className="flex space-x-2 text-xs">
              {(['MARKET', 'LIMIT', 'STOP_LOSS'] as const).map((t) => (
                <button
                  key={t}
                  type="button"
                  onClick={() => setOrderType(t)}
                  className={`flex-1 py-1.5 rounded border transition ${
                    orderType === t
                      ? 'border-blue-500 bg-blue-500/10 text-blue-300 font-semibold'
                      : 'border-[#2A3040] text-gray-400 hover:text-white'
                  }`}
                >
                  {t}
                </button>
              ))}
            </div>

            {/* Lots / Quantity + Limit/Trigger Price */}
            <div className="grid grid-cols-2 gap-3">
              <div>
                <div className="flex justify-between text-[11px] text-gray-400 mb-1">
                  <span>{lotSize > 1 ? `Lots (1 Lot = ${lotSize})` : 'Quantity'}</span>
                  <span className="font-mono text-gray-300">Qty: {quantity}</span>
                </div>
                <input
                  type="number"
                  min="1"
                  value={lots}
                  onChange={(e) => setLots(Math.max(1, parseInt(e.target.value, 10) || 1))}
                  className="w-full bg-[#0B0E14] border border-[#2A3040] rounded-lg px-3 py-2 text-sm text-white font-mono focus:outline-none focus:border-blue-500"
                  required
                />
              </div>

              <div>
                <label className="block text-[11px] text-gray-400 mb-1">
                  {orderType === 'MARKET' ? 'Market Price (₹)' : orderType === 'LIMIT' ? 'Limit Price (₹)' : 'Stop Trigger (₹)'}
                </label>
                <input
                  type="number"
                  step="any"
                  inputMode="decimal"
                  disabled={orderType === 'MARKET'}
                  value={orderType === 'MARKET' ? lastPrice.toFixed(2) : limitPrice}
                  onChange={(e) => setLimitPrice(e.target.value)}
                  className="w-full bg-[#0B0E14] border border-[#2A3040] rounded-lg px-3 py-2 text-sm text-white font-mono focus:outline-none focus:border-blue-500 disabled:opacity-60"
                  required
                />
              </div>
            </div>

            {/* Independent Stop Loss & Target Profit Controls */}
            <div className="rounded-lg border border-[#2A3040] bg-[#0B0E14] p-3 space-y-2.5">
              <div className="text-[11px] text-gray-400 flex items-center justify-between">
                <span>Optional Protective Orders (Set SL or TP independently · OCO)</span>
              </div>

              <div className="grid grid-cols-2 gap-2">
                <label className="flex items-center gap-2 cursor-pointer rounded border border-[#252d3b] bg-[#11151d] px-2.5 py-1.5 text-xs text-rose-300 font-semibold">
                  <input
                    type="checkbox"
                    checked={enableSL}
                    onChange={(e) => {
                      const checked = e.target.checked;
                      setEnableSL(checked);
                      if (checked && !stopLossPrice && executionPrice > 0) {
                        const sl = side === 'BUY' ? executionPrice * 0.99 : executionPrice * 1.01;
                        setStopLossPrice((Math.round(sl * 20) / 20).toFixed(2));
                      }
                    }}
                    className="rounded border-gray-600 bg-[#151922] text-rose-500"
                  />
                  <span>Stop Loss (SL)</span>
                </label>

                <label className="flex items-center gap-2 cursor-pointer rounded border border-[#252d3b] bg-[#11151d] px-2.5 py-1.5 text-xs text-emerald-300 font-semibold">
                  <input
                    type="checkbox"
                    checked={enableTP}
                    onChange={(e) => {
                      const checked = e.target.checked;
                      setEnableTP(checked);
                      if (checked && !targetPrice && executionPrice > 0) {
                        const tp = side === 'BUY' ? executionPrice * 1.02 : executionPrice * 0.98;
                        setTargetPrice((Math.round(tp * 20) / 20).toFixed(2));
                      }
                    }}
                    className="rounded border-gray-600 bg-[#151922] text-emerald-500"
                  />
                  <span>Target Profit (TP)</span>
                </label>
              </div>

              {enableSL && (
                <div className="rounded border border-rose-500/25 bg-[#151922] p-2.5 space-y-2">
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-[11px] font-semibold text-rose-400">Stop Loss Mode</span>
                    <div className="flex rounded border border-[#2A3040] overflow-hidden text-[10px]">
                      {(['MARKET', 'LIMIT'] as const).map((mode) => (
                        <button
                          key={mode}
                          type="button"
                          onClick={() => setStopLossExecution(mode)}
                          className={`px-2 py-0.5 font-semibold ${
                            stopLossExecution === mode ? 'bg-rose-600 text-white' : 'bg-[#0B0E14] text-gray-400'
                          }`}
                        >
                          {mode === 'MARKET' ? 'SL-M (Market+Slippage)' : 'SL-L (Limit)'}
                        </button>
                      ))}
                    </div>
                  </div>
                  <div className={`grid gap-2 ${stopLossExecution === 'LIMIT' ? 'grid-cols-2' : 'grid-cols-1'}`}>
                    <div>
                      <label className="block text-[10px] text-gray-400 mb-0.5">Trigger Price (₹)</label>
                      <input
                        type="number"
                        step="any"
                        inputMode="decimal"
                        value={stopLossPrice}
                        onChange={(e) => setStopLossPrice(e.target.value)}
                        placeholder="e.g. 420"
                        className="w-full bg-[#0B0E14] border border-rose-500/30 rounded px-2.5 py-1.5 text-xs text-white font-mono focus:outline-none focus:border-rose-400"
                      />
                    </div>
                    {stopLossExecution === 'LIMIT' && (
                      <div>
                        <label className="block text-[10px] text-gray-400 mb-0.5">SL Limit Price (₹)</label>
                        <input
                          type="number"
                          step="any"
                          inputMode="decimal"
                          value={stopLossLimitPrice}
                          onChange={(e) => setStopLossLimitPrice(e.target.value)}
                          placeholder={stopLossPrice || 'Limit cap'}
                          className="w-full bg-[#0B0E14] border border-rose-500/30 rounded px-2.5 py-1.5 text-xs text-white font-mono focus:outline-none focus:border-rose-400"
                        />
                      </div>
                    )}
                  </div>
                </div>
              )}

              {enableTP && (
                <div className="rounded border border-emerald-500/25 bg-[#151922] p-2.5 space-y-2">
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-[11px] font-semibold text-emerald-400">Target Execution</span>
                    <div className="flex rounded border border-[#2A3040] overflow-hidden text-[10px]">
                      {(['LIMIT', 'MARKET'] as const).map((mode) => (
                        <button
                          key={mode}
                          type="button"
                          onClick={() => setTargetExecution(mode)}
                          className={`px-2 py-0.5 font-semibold ${
                            targetExecution === mode ? 'bg-emerald-600 text-white' : 'bg-[#0B0E14] text-gray-400'
                          }`}
                        >
                          {mode === 'LIMIT' ? 'Limit (Exact)' : 'Market (w/ Slippage)'}
                        </button>
                      ))}
                    </div>
                  </div>
                  <div>
                    <label className="block text-[10px] text-gray-400 mb-0.5">Target Price (₹)</label>
                    <input
                      type="number"
                      step="any"
                      inputMode="decimal"
                      value={targetPrice}
                      onChange={(e) => setTargetPrice(e.target.value)}
                      placeholder="e.g. 435"
                      className="w-full bg-[#0B0E14] border border-emerald-500/30 rounded px-2.5 py-1.5 text-xs text-white font-mono focus:outline-none focus:border-emerald-400"
                    />
                  </div>
                </div>
              )}
            </div>

            {/* Itemized Zerodha Statutory Taxes & Margin */}
            <div className="p-3 rounded-lg bg-[#0B0E14] border border-[#2A3040] space-y-1.5 text-xs font-mono">
              <div className="flex items-center justify-between text-[11px] text-blue-300 font-sans pb-1 border-b border-[#1E2430]">
                <span className="flex items-center gap-1">
                  <Info className="w-3.5 h-3.5" />
                  <span>Zerodha Charge & Tax Breakdown ({breakdown?.segment_category || productType})</span>
                </span>
                <span>{preview?.brokerage_mode === 'CUSTOM' ? 'Custom Brok.' : 'Std'}</span>
              </div>
              <div className="grid grid-cols-2 gap-x-4 gap-y-1 text-[11px] text-gray-400">
                <div className="flex justify-between">
                  <span>Brokerage ({isOption ? 'Flat ₹20' : productType === 'CNC' ? '₹0 Free' : 'min ₹20 / 0.03%'}):</span>
                  <span className="text-gray-200">₹{(breakdown?.brokerage ?? 0).toFixed(2)}</span>
                </div>
                <div className="flex justify-between"><span>STT / CTT:</span><span className="text-gray-200">₹{(breakdown?.stt_ctt ?? 0).toFixed(2)}</span></div>
                <div className="flex justify-between"><span>Exch Txn:</span><span className="text-gray-200">₹{(breakdown?.exchange_txn ?? 0).toFixed(2)}</span></div>
                <div className="flex justify-between"><span>Stamp Duty:</span><span className="text-gray-200">₹{(breakdown?.stamp_duty ?? 0).toFixed(2)}</span></div>
                <div className="flex justify-between"><span>SEBI Fee:</span><span className="text-gray-200">₹{(breakdown?.sebi_charges ?? 0).toFixed(2)}</span></div>
                <div className="flex justify-between"><span>18% GST:</span><span className="text-gray-200">₹{(breakdown?.gst ?? 0).toFixed(2)}</span></div>
              </div>
              <div className="flex justify-between text-gray-300 pt-1 border-t border-[#1E2430]">
                <span>Margin Blocked:</span>
                <span>₹{Number(requiredMargin).toLocaleString('en-IN', { maximumFractionDigits: 2 })}</span>
              </div>
              <div className="flex justify-between text-amber-300">
                <span>Total Charges & Tax:</span>
                <span>₹{Number(totalCharges).toFixed(2)}</span>
              </div>
              <div className="flex justify-between font-bold pt-1 border-t border-[#2A3040] text-white">
                <span>Total Capital Req:</span>
                <span>₹{Number(totalRequired).toLocaleString('en-IN', { maximumFractionDigits: 2 })}</span>
              </div>
              <div className="flex justify-between text-[11px] text-gray-500">
                <span>Available Virtual Cash:</span>
                <span className="text-emerald-400">₹{availableCash.toLocaleString('en-IN', { maximumFractionDigits: 2 })}</span>
              </div>
            </div>

            {/* Submit */}
            <button
              type="submit"
              disabled={loading || (totalRequired > availableCash && (side === 'BUY' || productType !== 'CNC'))}
              className={`w-full py-2.5 rounded-lg font-bold text-sm text-white shadow-lg transition disabled:opacity-50 ${
                side === 'BUY'
                  ? 'bg-emerald-600 hover:bg-emerald-500 shadow-emerald-500/20'
                  : 'bg-rose-600 hover:bg-rose-500 shadow-rose-500/20'
              }`}
            >
              {loading ? 'Submitting Simulated Order...' : `${productType} · ${side} ${quantity} ${symbol}`}
            </button>
          </form>
        )}
      </div>
    </div>
  );
}
