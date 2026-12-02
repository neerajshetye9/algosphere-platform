'use client';

import React, { FormEvent, useEffect, useRef, useState } from 'react';
import { Bell, BellRing, Plus, Trash2, X } from 'lucide-react';

type ReplayAlert = {
  id: string;
  symbol: string;
  direction: 'ABOVE' | 'BELOW';
  price: number;
  state: 'ARMED' | 'TRIGGERED';
  createdAt: string;
  triggeredAt?: string;
  triggeredPrice?: number;
};

interface ReplayAlertsPanelProps {
  symbol: string;
  replaySessionId: string | null;
  price: number;
  timestamp: string | null;
}

const STORAGE_KEY = 'algosphere:replay-price-alerts:v1';

export default function ReplayAlertsPanel({ symbol, replaySessionId, price, timestamp }: ReplayAlertsPanelProps) {
  const [alerts, setAlerts] = useState<ReplayAlert[]>([]);
  const [hydrated, setHydrated] = useState(false);
  const [open, setOpen] = useState(false);
  const [direction, setDirection] = useState<'ABOVE' | 'BELOW'>('ABOVE');
  const [target, setTarget] = useState('');
  const [toast, setToast] = useState<string | null>(null);
  const previous = useRef<{ sessionId: string | null; symbol: string; price: number } | null>(null);

  useEffect(() => {
    try {
      const saved = localStorage.getItem(STORAGE_KEY);
      if (saved) setAlerts(JSON.parse(saved));
    } catch {
      setAlerts([]);
    }
    setHydrated(true);
  }, []);

  useEffect(() => {
    if (hydrated) localStorage.setItem(STORAGE_KEY, JSON.stringify(alerts));
  }, [alerts, hydrated]);

  useEffect(() => {
    if (!replaySessionId || !Number.isFinite(price) || price <= 0) {
      previous.current = null;
      return;
    }

    const prior = previous.current;
    if (!prior || prior.sessionId !== replaySessionId || prior.symbol !== symbol) {
      previous.current = { sessionId: replaySessionId, symbol, price };
      return;
    }

    const newlyTriggered = alerts.filter((alert) => {
      if (alert.state !== 'ARMED' || alert.symbol !== symbol) return false;
      const crossed = alert.direction === 'ABOVE'
        ? prior.price < alert.price && price >= alert.price
        : prior.price > alert.price && price <= alert.price;
      return crossed;
    });
    if (newlyTriggered.length) {
      const triggeredIds = new Set(newlyTriggered.map((alert) => alert.id));
      setAlerts((current) => current.map((alert) => triggeredIds.has(alert.id)
        ? { ...alert, state: 'TRIGGERED', triggeredAt: timestamp || new Date().toISOString(), triggeredPrice: price }
        : alert));
    }
    previous.current = { sessionId: replaySessionId, symbol, price };

    if (newlyTriggered.length) {
      const message = `${newlyTriggered[0].symbol} crossed ${newlyTriggered[0].direction.toLowerCase()} ₹${newlyTriggered[0].price.toFixed(2)} at ₹${price.toFixed(2)}`;
      setToast(message);
      window.setTimeout(() => setToast(null), 6000);
      if ('Notification' in window && Notification.permission === 'granted') {
        new Notification('AlgoSphere replay alert', { body: message });
      }
    }
  }, [alerts, replaySessionId, symbol, price, timestamp]);

  const createAlert = async (event: FormEvent) => {
    event.preventDefault();
    const value = Number(target);
    if (!Number.isFinite(value) || value <= 0) return;
    if ('Notification' in window && Notification.permission === 'default') {
      try { await Notification.requestPermission(); } catch { /* in-app alerts remain enabled */ }
    }
    const alert: ReplayAlert = {
      id: crypto.randomUUID(), symbol, direction, price: value,
      state: 'ARMED', createdAt: new Date().toISOString(),
    };
    setAlerts((current) => [alert, ...current]);
    setTarget('');
    setOpen(false);
  };

  const removeAlert = (id: string) => setAlerts((current) => current.filter((alert) => alert.id !== id));
  const visibleAlerts = alerts.filter((alert) => alert.symbol === symbol);

  return (
    <div className="relative rounded-lg border border-[#252d3b] bg-[#11151d]">
      <div className="flex flex-wrap items-center justify-between gap-2 px-3 py-2">
        <div className="flex items-center gap-2 text-xs">
          <Bell className="h-3.5 w-3.5 text-amber-300" />
          <span className="font-semibold text-gray-200">Replay price alerts</span>
          <span className="rounded bg-[#202735] px-1.5 py-0.5 font-mono text-[10px] text-gray-400">{visibleAlerts.length}</span>
          {!replaySessionId && <span className="text-[10px] text-gray-500">Armed · triggers when replay advances</span>}
        </div>
        <button onClick={() => setOpen((value) => !value)} className="flex items-center gap-1 rounded bg-[#202735] px-2.5 py-1 text-[11px] text-gray-200 hover:bg-[#293448]">
          <Plus className="h-3 w-3" /> Create alert
        </button>
      </div>

      {open && (
        <form onSubmit={createAlert} className="grid gap-2 border-t border-[#252d3b] p-3 sm:grid-cols-[1fr_1fr_1.2fr_auto] sm:items-end">
          <label className="text-[10px] text-gray-400">Instrument<span className="mt-1 block font-mono text-xs text-white">{symbol}</span></label>
          <label className="text-[10px] text-gray-400">Condition
            <select value={direction} onChange={(event) => setDirection(event.target.value as 'ABOVE' | 'BELOW')} className="mt-1 block w-full rounded border border-[#354054] bg-[#0b0e14] px-2 py-1.5 text-xs text-white">
              <option value="ABOVE">Crosses above</option><option value="BELOW">Crosses below</option>
            </select>
          </label>
          <label className="text-[10px] text-gray-400">Target price (₹)
            <input value={target} onChange={(event) => setTarget(event.target.value)} type="number" min="0.01" step="0.05" required placeholder={price > 0 ? price.toFixed(2) : 'Enter price'} className="mt-1 block w-full rounded border border-[#354054] bg-[#0b0e14] px-2 py-1.5 font-mono text-xs text-white" />
          </label>
          <div className="flex gap-1">
            <button type="submit" className="rounded bg-blue-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-blue-500">Save</button>
            <button type="button" onClick={() => setOpen(false)} className="rounded border border-[#354054] px-2 text-gray-400 hover:text-white" aria-label="Close alert form"><X className="h-3.5 w-3.5" /></button>
          </div>
        </form>
      )}

      {visibleAlerts.length > 0 && (
        <div className="flex flex-wrap gap-2 border-t border-[#252d3b] px-3 py-2">
          {visibleAlerts.slice(0, 6).map((alert) => (
            <div key={alert.id} className={`flex items-center gap-1.5 rounded border px-2 py-1 text-[10px] ${alert.state === 'TRIGGERED' ? 'border-amber-400/30 bg-amber-400/10 text-amber-200' : 'border-[#30394a] bg-[#0d1118] text-gray-300'}`}>
              {alert.state === 'TRIGGERED' ? <BellRing className="h-3 w-3" /> : <Bell className="h-3 w-3" />}
              <span>{alert.direction === 'ABOVE' ? '↑' : '↓'} ₹{alert.price.toFixed(2)} · {alert.state === 'ARMED' ? 'armed' : `hit ₹${alert.triggeredPrice?.toFixed(2)}`}</span>
              <button onClick={() => removeAlert(alert.id)} title="Delete alert" className="ml-0.5 text-gray-500 hover:text-white"><Trash2 className="h-3 w-3" /></button>
            </div>
          ))}
        </div>
      )}
      {toast && <div role="alert" className="absolute right-3 top-12 z-50 max-w-sm rounded-lg border border-amber-400/40 bg-[#211b0d] px-3 py-2 text-xs text-amber-100 shadow-xl">{toast}</div>}
    </div>
  );
}
