'use client';

import React, { useState, useEffect } from 'react';
import { X, ShieldAlert, CheckCircle2, AlertTriangle } from 'lucide-react';
import { api } from '@/lib/api';

interface OrderModalProps {
  isOpen: boolean;
  onClose: () => void;
  symbol: string;
  lastPrice: number;
  availableCash: number;
  onOrderSuccess: () => void;
  initialSide?: 'BUY' | 'SELL';
}

export default function OrderModal({
  isOpen,
  onClose,
  symbol,
  lastPrice,
  availableCash,
  onOrderSuccess,
  initialSide = 'BUY',
}: OrderModalProps) {
  const [side, setSide] = useState<'BUY' | 'SELL'>(initialSide);
  const [orderType, setOrderType] = useState<'MARKET' | 'LIMIT' | 'STOP_LOSS'>('MARKET');
  const [quantity, setQuantity] = useState<number>(10);
  const [limitPrice, setLimitPrice] = useState<number>(lastPrice);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [success, setSuccess] = useState(false);

  useEffect(() => {
    if (isOpen) {
      setSide(initialSide);
      setLimitPrice(lastPrice);
      setError(null);
    }
  }, [isOpen, initialSide, lastPrice]);

  if (!isOpen) return null;

  // Approximate charges (Flat ₹20 + 0.003% statutory turnover)
  const executionPrice = orderType === 'MARKET' ? lastPrice : limitPrice;
  const estimatedTurnover = executionPrice * quantity;
  const estimatedCharges = 20.0 + (estimatedTurnover * 0.00003);
  const totalRequired = side === 'BUY' ? estimatedTurnover + estimatedCharges : estimatedCharges;

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setLoading(true);

    try {
      await api.placeOrder({
        symbol,
        side,
        order_type: orderType,
        quantity,
        limit_price: orderType !== 'MARKET' ? limitPrice : null,
        idempotency_key: `order_${Date.now()}_${Math.random().toString(36).substring(7)}`,
      });

      setSuccess(true);
      setTimeout(() => {
        setSuccess(false);
        onOrderSuccess();
        onClose();
      }, 1200);
    } catch (err: any) {
      setError(err.message || 'Failed to place simulated order');
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/70 backdrop-blur-sm animate-fadeIn">
      <div className="relative w-full max-w-md bg-[#151922] border border-[#2A3040] rounded-xl shadow-2xl overflow-hidden">
        
        {/* Header */}
        <div className="flex items-center justify-between px-5 py-4 border-b border-[#2A3040] bg-[#0B0E14]">
          <div className="flex items-center space-x-2">
            <span className="font-bold text-white text-base">{symbol}</span>
            <span className="text-xs px-2 py-0.5 rounded bg-[#2A3040] text-gray-300 font-mono">
              ₹{lastPrice.toFixed(2)}
            </span>
          </div>
          <button
            onClick={onClose}
            className="text-gray-400 hover:text-white p-1 rounded-md hover:bg-[#1E2430] transition"
          >
            <X className="w-5 h-5" />
          </button>
        </div>

        {/* Paper Trading Banner */}
        <div className="px-5 py-2 bg-amber-500/10 border-b border-amber-500/20 flex items-center space-x-2 text-amber-400 text-xs">
          <ShieldAlert className="w-4 h-4 shrink-0" />
          <span>Simulated Paper Trade — No real money or broker involved</span>
        </div>

        {success ? (
          <div className="p-8 text-center space-y-3">
            <CheckCircle2 className="w-12 h-12 text-emerald-400 mx-auto animate-bounce" />
            <h4 className="text-base font-bold text-white">Order Executed Successfully!</h4>
            <p className="text-xs text-gray-400">
              {side} {quantity} {symbol} @ ₹{executionPrice.toFixed(2)}
            </p>
          </div>
        ) : (
          <form onSubmit={handleSubmit} className="p-5 space-y-4">
            {error && (
              <div className="p-3 rounded-lg bg-rose-500/10 border border-rose-500/30 text-rose-400 text-xs flex items-center space-x-2">
                <AlertTriangle className="w-4 h-4 shrink-0" />
                <span>{error}</span>
              </div>
            )}

            {/* Side Switch */}
            <div className="grid grid-cols-2 gap-2 p-1 bg-[#0B0E14] rounded-lg border border-[#2A3040]">
              <button
                type="button"
                onClick={() => setSide('BUY')}
                className={`py-2 rounded-md font-bold text-xs transition ${
                  side === 'BUY'
                    ? 'bg-emerald-600 text-white shadow-md'
                    : 'text-gray-400 hover:text-white'
                }`}
              >
                BUY
              </button>
              <button
                type="button"
                onClick={() => setSide('SELL')}
                className={`py-2 rounded-md font-bold text-xs transition ${
                  side === 'SELL'
                    ? 'bg-rose-600 text-white shadow-md'
                    : 'text-gray-400 hover:text-white'
                }`}
              >
                SELL
              </button>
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
                      ? 'border-blue-500 bg-blue-500/10 text-blue-400 font-semibold'
                      : 'border-[#2A3040] text-gray-400 hover:text-white'
                  }`}
                >
                  {t}
                </button>
              ))}
            </div>

            {/* Quantity */}
            <div>
              <div className="flex justify-between text-xs text-gray-400 mb-1">
                <span>Quantity</span>
                <span>Lot: 1</span>
              </div>
              <input
                type="number"
                min="1"
                value={quantity}
                onChange={(e) => setQuantity(Math.max(1, parseInt(e.target.value) || 1))}
                className="w-full bg-[#0B0E14] border border-[#2A3040] rounded-lg px-3 py-2 text-sm text-white font-mono focus:outline-none focus:border-blue-500"
                required
              />
            </div>

            {/* Limit Price */}
            {orderType !== 'MARKET' && (
              <div>
                <label className="block text-xs text-gray-400 mb-1">Limit Price (₹)</label>
                <input
                  type="number"
                  step="0.05"
                  value={limitPrice}
                  onChange={(e) => setLimitPrice(parseFloat(e.target.value) || lastPrice)}
                  className="w-full bg-[#0B0E14] border border-[#2A3040] rounded-lg px-3 py-2 text-sm text-white font-mono focus:outline-none focus:border-blue-500"
                  required
                />
              </div>
            )}

            {/* Financial Summary */}
            <div className="p-3 rounded-lg bg-[#0B0E14] border border-[#2A3040] space-y-1.5 text-xs font-mono">
              <div className="flex justify-between text-gray-400">
                <span>Turnover:</span>
                <span className="text-gray-200">₹{estimatedTurnover.toFixed(2)}</span>
              </div>
              <div className="flex justify-between text-gray-400">
                <span>Est. Charges & Tax:</span>
                <span className="text-gray-200">₹{estimatedCharges.toFixed(2)}</span>
              </div>
              <div className="flex justify-between font-semibold pt-1 border-t border-[#2A3040]">
                <span className="text-gray-300">Total Capital Req:</span>
                <span className="text-white">₹{totalRequired.toFixed(2)}</span>
              </div>
              <div className="flex justify-between text-[11px] text-gray-500 pt-1">
                <span>Available Virtual Cash:</span>
                <span className="text-emerald-400">₹{availableCash.toLocaleString('en-IN', { maximumFractionDigits: 2 })}</span>
              </div>
            </div>

            {/* Submit Button */}
            <button
              type="submit"
              disabled={loading || (side === 'BUY' && totalRequired > availableCash)}
              className={`w-full py-2.5 rounded-lg font-bold text-sm text-white shadow-lg transition disabled:opacity-50 ${
                side === 'BUY'
                  ? 'bg-emerald-600 hover:bg-emerald-700 shadow-emerald-500/20'
                  : 'bg-rose-600 hover:bg-rose-700 shadow-rose-500/20'
              }`}
            >
              {loading ? 'Processing...' : `${side} ${quantity} ${symbol}`}
            </button>
          </form>
        )}

      </div>
    </div>
  );
}
