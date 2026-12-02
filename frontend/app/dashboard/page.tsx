'use client';

import React, { useState, useEffect, useMemo, useRef } from 'react';
import {
  Search, Plus, ArrowUpRight, ArrowDownRight, RefreshCw,
  Layers, Trash2, X, SlidersHorizontal, ShieldAlert
} from 'lucide-react';
import TradingChart, { LiveTick } from '@/components/TradingChart';
import ReplayControls from '@/components/ReplayControls';
import ReplayAlertsPanel from '@/components/ReplayAlertsPanel';
import OrderModal, { SelectedInstrumentMeta } from '@/components/OrderModal';
import OptionChainModal from '@/components/OptionChainModal';
import { api, getAuthToken } from '@/lib/api';
import { marketWS } from '@/lib/websocket';

export default function DashboardPage() {
  const [user, setUser] = useState<any>(null);
  const [instruments, setInstruments] = useState<any[]>([]);
  const [watchlists, setWatchlists] = useState<any[]>([]);
  const [activeWatchlistId, setActiveWatchlistId] = useState<string>('');
  const [selectedInstrument, setSelectedInstrument] = useState<SelectedInstrumentMeta>({
    symbol: 'NIFTY50',
    instrument_key: 'NSE_INDEX|Nifty 50',
    exchange: 'NSE',
    segment: 'NSE_INDEX',
    instrument_type: 'INDEX',
    lot_size: 65,
  });
  const [timeframe, setTimeframe] = useState<string>('5m');
  const [quotes, setQuotes] = useState<Record<string, any>>({});
  const [portfolio, setPortfolio] = useState<any>(null);
  const [orders, setOrders] = useState<any[]>([]);
  const [trades, setTrades] = useState<any[]>([]);
  const [tradeSummary, setTradeSummary] = useState<any>(null);
  const [activeTab, setActiveTab] = useState<'POSITIONS' | 'ORDERS' | 'TRADES'>('POSITIONS');

  // Order Ticket State
  const [isOrderModalOpen, setIsOrderModalOpen] = useState(false);
  const [orderModalSide, setOrderModalSide] = useState<'BUY' | 'SELL'>('BUY');
  const [orderModalType, setOrderModalType] = useState<'MARKET' | 'LIMIT' | 'STOP_LOSS'>('MARKET');
  const [orderModalPrice, setOrderModalPrice] = useState<number | null>(null);

  // Bracket Editor State (from Positions Table)
  const [bracketTargetPos, setBracketTargetPos] = useState<any>(null);
  const [bracketSLEnabled, setBracketSLEnabled] = useState<boolean>(true);
  const [bracketSL, setBracketSL] = useState<string>('');
  const [bracketSLMode, setBracketSLMode] = useState<'MARKET' | 'LIMIT'>('MARKET');
  const [bracketSLLimit, setBracketSLLimit] = useState<string>('');
  const [bracketTPEnabled, setBracketTPEnabled] = useState<boolean>(true);
  const [bracketTP, setBracketTP] = useState<string>('');
  const [bracketTPMode, setBracketTPMode] = useState<'LIMIT' | 'MARKET'>('LIMIT');

  // Option Chain & Upstox Status
  const [isOptionChainOpen, setIsOptionChainOpen] = useState(false);
  const [upstoxStatus, setUpstoxStatus] = useState<any>(null);
  const [refreshingMaster, setRefreshingMaster] = useState(false);

  // Replay State
  const [replaySessionId, setReplaySessionId] = useState<string | null>(null);
  const [replayTimestamp, setReplayTimestamp] = useState<string | null>(null);
  const [replayBar, setReplayBar] = useState<any>(null);
  const [replayStartAt, setReplayStartAt] = useState<string | null>(null);
  const [selectingReplayStart, setSelectingReplayStart] = useState(false);

  // Search & Watchlist UI
  const [searchQuery, setSearchQuery] = useState('');
  const [segmentFilter, setSegmentFilter] = useState<string>('');
  const [newWatchlistName, setNewWatchlistName] = useState('');
  const [showNewWatchlist, setShowNewWatchlist] = useState(false);
  const [liveTick, setLiveTick] = useState<LiveTick | null>(null);
  const [marketDataSource, setMarketDataSource] = useState<'UPSTOX V3' | 'UPSTOX LIVE' | 'TOKEN REQUIRED' | 'TOKEN EXPIRED'>('UPSTOX V3');
  const [actionToast, setActionToast] = useState<string | null>(null);
  const [exchangeClockOffsetSec, setExchangeClockOffsetSec] = useState<number>(0);
  const lastUserRefreshRef = useRef<number>(0);

  const selectedSymbol = selectedInstrument.symbol;

  const notify = (msg: string) => {
    setActionToast(msg);
    window.setTimeout(() => setActionToast(null), 3500);
  };

  const refreshUserData = () => {
    if (!getAuthToken()) return;
    api.getPortfolio().then(setPortfolio).catch(() => {});
    api.getOrders().then(setOrders).catch(() => {});
    api.getTrades().then(setTrades).catch(() => {});
    api.getTradeSummary().then(setTradeSummary).catch(() => {});
  };

  const refreshWatchlists = async () => {
    if (!getAuthToken()) return;
    try {
      const wls = await api.getWatchlists();
      setWatchlists(wls);
      if (wls.length > 0 && !wls.some((w: any) => w.id === activeWatchlistId)) {
        setActiveWatchlistId(wls[0].id);
      }
    } catch {
      /* ignore if unauthenticated */
    }
  };

  // Load initial user profile, Upstox status, watchlists, and starter/searched instruments
  useEffect(() => {
    const syncUpstoxStatus = () => {
      if (!getAuthToken()) return;
      api.getUpstoxStatus()
        .then((st) => {
          setUpstoxStatus(st);
          if (typeof st.exchange_time_epoch === 'number' && Number.isFinite(st.exchange_time_epoch)) {
            setExchangeClockOffsetSec(st.exchange_time_epoch - Date.now() / 1000);
          }
          if (!st.token_configured) setMarketDataSource('TOKEN REQUIRED');
          else if (st.last_error && String(st.last_error).includes('401')) setMarketDataSource('TOKEN EXPIRED');
          else if (st.feed_status === 'CONNECTED') setMarketDataSource('UPSTOX LIVE');
          else setMarketDataSource('UPSTOX V3');
        })
        .catch(() => {});
    };

    if (getAuthToken()) {
      api.getMe().then(setUser).catch(() => {});
      syncUpstoxStatus();
      void refreshWatchlists();
      refreshUserData();
    } else {
      setMarketDataSource('TOKEN REQUIRED');
    }

    api.getInstruments('', undefined, 30)
      .then((data) => {
        setInstruments(data);
      })
      .catch(() => {});

    const statusTimer = window.setInterval(() => {
      if (!document.hidden) syncUpstoxStatus();
    }, 10000);
    return () => window.clearInterval(statusTimer);
  }, []);

  // Live debounced Upstox instrument search across Equity, Indices, FnO, Commodities
  useEffect(() => {
    const timer = window.setTimeout(() => {
      api.getInstruments(searchQuery, segmentFilter || undefined, 40)
        .then(setInstruments)
        .catch(() => {});
    }, 180);
    return () => window.clearTimeout(timer);
  }, [searchQuery, segmentFilter]);

  const activeWatchlist = useMemo(
    () => watchlists.find((w) => w.id === activeWatchlistId) || watchlists[0] || null,
    [watchlists, activeWatchlistId]
  );

  // Fetch & continuously sync quotes for active watchlist symbols & selected instrument (REST fallback alongside WS)
  useEffect(() => {
    const wlSyms: string[] = (activeWatchlist?.items || []).map((i: any) => i.instrument_key || i.symbol);
    const syms = Array.from(new Set([selectedInstrument.instrument_key || selectedSymbol, ...wlSyms])).filter(Boolean);
    if (!syms.length) return;

    const applyQuoteBatch = () => {
      if (replaySessionId) return;
      api.getQuotes(syms.join(','))
        .then((data) => {
          const qMap: Record<string, any> = {};
          const aliasMap: Record<string, string> = {
            NIFTY: 'NIFTY50',
            NIFTY50: 'NIFTY',
            'NIFTY 50': 'NIFTY50',
            'NIFTY BANK': 'BANKNIFTY',
          };
          data.forEach((q) => {
            const symUp = String(q.symbol || '').toUpperCase();
            if (symUp) {
              qMap[symUp] = q;
              qMap[q.symbol] = q;
              const alias = aliasMap[symUp];
              if (alias) qMap[alias] = q;
            }
            if (
              selectedInstrument.instrument_key &&
              (symUp === selectedSymbol.toUpperCase() || aliasMap[symUp] === selectedSymbol.toUpperCase())
            ) {
              qMap[selectedInstrument.instrument_key] = q;
              qMap[selectedSymbol.toUpperCase()] = q;
            }
          });
          setQuotes((prev) => ({ ...prev, ...qMap }));
        })
        .catch(() => {});
    };

    applyQuoteBatch();
    const quotePoll = window.setInterval(() => {
      if (!document.hidden && !replaySessionId) applyQuoteBatch();
    }, 3000);
    return () => window.clearInterval(quotePoll);
  }, [activeWatchlist, selectedSymbol, selectedInstrument.instrument_key, replaySessionId]);

  // Connect authenticated WebSocket & subscribe to active symbol + watchlist + open positions
  useEffect(() => {
    const token = getAuthToken();
    if (!token) return;
    marketWS.connect(token);

    const wlKeys = (activeWatchlist?.items || []).map((i: any) => i.instrument_key || i.symbol);
    const posKeys = (portfolio?.positions || []).map((p: any) => p.instrument_key || p.symbol);
    const subKeys = Array.from(
      new Set([selectedSymbol, selectedInstrument.instrument_key || '', ...wlKeys, ...posKeys].filter(Boolean))
    );
    marketWS.subscribe(subKeys);

    const unsub = marketWS.onMessage((msg) => {
      if (msg.type === 'QUOTE_UPDATE' && msg.data) {
        const q = msg.data;
        setQuotes((prev) => ({ ...prev, [q.symbol]: q }));
      }
      if (msg.type === 'MARKET_DATA_UPDATE' && msg.data && !replaySessionId) {
        const tick = msg.data;
        const tickKey = String(tick.instrument_key || '');
        const tickSym = String(tick.symbol || tick.trading_symbol || tickKey).toUpperCase();
        const previousClose = Number(tick.previous_close || 0);
        const lastPrice = Number(tick.last_price || 0);
        const qObj = {
          symbol: tickSym,
          instrument_key: tickKey,
          last_price: lastPrice,
          close: previousClose,
          change: lastPrice - previousClose,
          change_pct: previousClose ? ((lastPrice - previousClose) / previousClose) * 100 : 0,
          volume: tick.volume ?? 0,
          open_interest: tick.open_interest ?? null,
          timestamp: tick.market_timestamp,
          source: tick.source,
        };
        const matchesSelected =
          tickSym === selectedSymbol.toUpperCase() ||
          (selectedInstrument.instrument_key && tickKey === selectedInstrument.instrument_key);
        setQuotes((prev) => ({
          ...prev,
          [tickSym]: qObj,
          ...(tickKey ? { [tickKey]: qObj } : {}),
          ...(matchesSelected ? { [selectedSymbol.toUpperCase()]: qObj } : {}),
        }));
        if (matchesSelected) {
          setMarketDataSource('UPSTOX LIVE');
          setLiveTick({
            symbol: selectedSymbol,
            instrument_key: tickKey,
            price: lastPrice,
            timestamp: tick.market_timestamp,
            volume: tick.volume,
          });
          // Keep open position unrealized PnL responsive without hammering REST on every tick
          const nowMs = Date.now();
          if (nowMs - lastUserRefreshRef.current > 2500) {
            lastUserRefreshRef.current = nowMs;
            refreshUserData();
          }
        }
      }
      if (msg.type === 'REPLAY_QUOTE_UPDATE' && msg.data && msg.session_id === replaySessionId) {
        const q = msg.data;
        if (q.symbol !== selectedSymbol) return;
        setReplayTimestamp(q.timestamp);
        setQuotes((prev) => ({ ...prev, [q.symbol]: q }));
        setReplayBar({
          timestamp: q.timestamp,
          open: q.open,
          high: q.high,
          low: q.low,
          close: q.close,
          volume: q.volume,
        });
      }
    });

    return () => {
      unsub();
    };
  }, [selectedSymbol, selectedInstrument.instrument_key, activeWatchlist, replaySessionId]);

  useEffect(() => {
    if (!replaySessionId) return;
    refreshUserData();
    const timer = window.setInterval(refreshUserData, 1000);
    return () => window.clearInterval(timer);
  }, [replaySessionId]);

  const selectInstrument = (item: any) => {
    const sym = (item.trading_symbol || item.symbol || item.name).toUpperCase();
    const key = item.instrument_key || item.id;
    const cachedMatch = instruments.find(
      (i) => (key && i.instrument_key === key) || i.symbol?.toUpperCase() === sym
    );
    const exch = item.exchange || cachedMatch?.exchange || 'NSE';
    const seg = item.segment || cachedMatch?.segment || 'NSE_EQ';
    const instType = item.instrument_type || cachedMatch?.instrument_type || 'EQ';
    const lot = item.lot_size || cachedMatch?.lot_size || 1;
    setSelectedInstrument({
      symbol: sym,
      instrument_key: key,
      exchange: exch,
      segment: seg,
      instrument_type: instType,
      lot_size: lot,
    });
    if (!item.instrument_type || !item.lot_size) {
      api.getInstruments(key || sym, seg || undefined, 5)
        .then((rows) => {
          const found = rows.find((r) => (key && r.instrument_key === key) || r.symbol?.toUpperCase() === sym);
          if (found) {
            setSelectedInstrument((prev) =>
              prev.symbol === sym
                ? {
                    ...prev,
                    instrument_key: found.instrument_key || prev.instrument_key,
                    exchange: found.exchange || prev.exchange,
                    segment: found.segment || prev.segment,
                    instrument_type: found.instrument_type || prev.instrument_type,
                    lot_size: found.lot_size || prev.lot_size,
                  }
                : prev
            );
          }
        })
        .catch(() => {});
    }
  };

  const handleRefreshMaster = async () => {
    setRefreshingMaster(true);
    try {
      const res = await api.refreshUpstoxInstruments();
      notify(`Upstox BOD Master refreshed (${Number(res.record_count).toLocaleString()} contracts indexed)`);
      const data = await api.getInstruments(searchQuery, segmentFilter || undefined, 40);
      setInstruments(data);
    } catch (e: any) {
      notify(`Refresh failed: ${e.message}`);
    } finally {
      setRefreshingMaster(false);
    }
  };

  const handleCreateWatchlist = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newWatchlistName.trim()) return;
    try {
      const created = await api.createWatchlist(newWatchlistName.trim(), [selectedSymbol]);
      setNewWatchlistName('');
      setShowNewWatchlist(false);
      await refreshWatchlists();
      setActiveWatchlistId(created.id);
    } catch (err: any) {
      notify(err.message || 'Could not create watchlist');
    }
  };

  const handleAddToActiveWatchlist = async (inst: any) => {
    if (!activeWatchlist) return;
    try {
      await api.addToWatchlist(activeWatchlist.id, {
        symbol: (inst.symbol || inst.trading_symbol).toUpperCase(),
        instrument_key: inst.instrument_key,
        exchange: inst.exchange || 'NSE',
        segment: inst.segment || 'NSE_EQ',
      });
      await refreshWatchlists();
      notify(`Added ${inst.symbol || inst.trading_symbol} to ${activeWatchlist.name}`);
    } catch (err: any) {
      notify(err.message || 'Could not add symbol');
    }
  };

  const handleRemoveFromWatchlist = async (sym: string) => {
    if (!activeWatchlist) return;
    try {
      await api.removeFromWatchlist(activeWatchlist.id, sym);
      await refreshWatchlists();
    } catch {
      /* ignore */
    }
  };

  // Interactive Chart Callbacks (SL/TP Drag, Order Modify, Close Position)
  const handleModifyOrder = async (orderId: string, newPrice: number) => {
    const ord = orders.find((o) => String(o.id) === String(orderId));
    if (!ord) return;
    const isStop = ord.order_type === 'STOP_LOSS';
    try {
      await api.modifyOrder(
        orderId,
        isStop ? { stop_price: newPrice } : { limit_price: newPrice }
      );
      refreshUserData();
      notify(`Updated ${ord.order_role || ord.order_type} to ₹${newPrice.toFixed(2)}`);
    } catch (err: any) {
      notify(`Modify failed: ${err.message}`);
    }
  };

  const handleCancelOrder = async (orderId: string) => {
    try {
      await api.cancelOrder(orderId);
      refreshUserData();
      notify('Pending order cancelled');
    } catch (err: any) {
      notify(`Cancel failed: ${err.message}`);
    }
  };

  const handleClosePosition = async (positionId: string) => {
    try {
      await api.closePosition(positionId);
      refreshUserData();
      notify('Position squared off at market');
    } catch (err: any) {
      notify(`Close failed: ${err.message}`);
    }
  };

  const handleUpdateBracket = async (positionId: string, role: 'SL' | 'TP', newPrice: number) => {
    try {
      await api.updatePositionBracket(
        positionId,
        role === 'SL' ? { stop_loss_price: newPrice } : { target_price: newPrice }
      );
      refreshUserData();
      notify(`${role} line updated to ₹${newPrice.toFixed(2)}`);
    } catch (err: any) {
      notify(`Bracket failed: ${err.message}`);
    }
  };

  const handleSaveBracketModal = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!bracketTargetPos) return;
    try {
      const slPrice = bracketSLEnabled && bracketSL ? parseFloat(bracketSL) : undefined;
      const slLim =
        bracketSLEnabled && bracketSLMode === 'LIMIT' && bracketSLLimit
          ? parseFloat(bracketSLLimit)
          : undefined;
      const tpPrice = bracketTPEnabled && bracketTP ? parseFloat(bracketTP) : undefined;
      await api.updatePositionBracket(bracketTargetPos.id, {
        stop_loss_price: slPrice && slPrice > 0 ? slPrice : undefined,
        stop_loss_limit_price: slLim && slLim > 0 ? slLim : undefined,
        stop_loss_execution: bracketSLMode,
        target_price: tpPrice && tpPrice > 0 ? tpPrice : undefined,
        target_execution: bracketTPMode,
        clear_stop_loss: !bracketSLEnabled,
        clear_target: !bracketTPEnabled,
      });
      setBracketTargetPos(null);
      refreshUserData();
      notify('Position SL / TP updated & plotted on chart');
    } catch (err: any) {
      notify(err.message || 'Invalid SL / TP price');
    }
  };

  const currentQuote =
    quotes[selectedSymbol] ||
    quotes[selectedSymbol.toUpperCase()] ||
    (selectedInstrument.instrument_key ? quotes[selectedInstrument.instrument_key] : null) || {
      last_price: 0,
      change: 0,
      change_pct: 0,
    };

  const isSearching = Boolean(searchQuery.trim() || segmentFilter);
  const watchlistItems: any[] = activeWatchlist?.items || [];

  return (
    <div className="mx-auto w-full max-w-[1680px] space-y-4 px-3 py-4 sm:px-5 lg:px-7">
      {/* Top Terminal Header */}
      <div className="flex flex-wrap items-end justify-between gap-3 border-b border-[#252d3b] pb-4">
        <div>
          <div className="mb-1 flex items-center gap-2 text-[10px] font-bold uppercase tracking-[0.2em] text-blue-400">
            <span className={`h-1.5 w-1.5 rounded-full ${upstoxStatus?.token_configured ? 'bg-emerald-400' : 'bg-amber-400'}`} />
            AlgoSphere Trading Terminal · Upstox Market Data Only
          </div>
          <h1 className="text-xl font-semibold tracking-tight text-white sm:text-2xl">
            {selectedInstrument.exchange} <span className="text-gray-500">/</span> {selectedSymbol}
            <span className="ml-2 rounded bg-[#1B2230] px-2 py-0.5 font-mono text-[11px] font-normal text-gray-300">
              {selectedInstrument.instrument_key || selectedSymbol}
            </span>
          </h1>
          <p className="mt-1 text-xs text-gray-400">
            {marketDataSource} · NSE/BSE/MCX/FnO · Zerodha-exact taxes & brokerage · User: {user?.full_name || 'Guest'}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-3">
          {actionToast && (
            <div className="rounded-lg border border-blue-500/40 bg-blue-500/15 px-3 py-1.5 text-xs text-blue-200">
              {actionToast}
            </div>
          )}

          <button
            onClick={() => setIsOptionChainOpen(true)}
            className="flex items-center gap-1.5 rounded-lg border border-blue-500/40 bg-blue-600/15 px-3 py-2 text-xs font-semibold text-blue-300 transition hover:bg-blue-600/25"
          >
            <Layers className="h-4 w-4" />
            <span>Option Chain (ATM/OTM/OI)</span>
          </button>

          <button
            onClick={() => void handleRefreshMaster()}
            disabled={refreshingMaster}
            title="Download latest Upstox BOD Instrument Master (NSE, BSE, MCX, FnO)"
            className="flex items-center gap-1.5 rounded-lg border border-[#252d3b] bg-[#11151d] px-3 py-2 text-xs text-gray-300 transition hover:bg-[#1a202c]"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${refreshingMaster ? 'animate-spin' : ''}`} />
            <span>{refreshingMaster ? 'Indexing Master...' : 'Sync Upstox Symbols'}</span>
          </button>

          <div className="flex items-center gap-4 rounded-lg border border-[#252d3b] bg-[#11151d] px-4 py-2">
            <div>
              <div className="text-[9px] font-semibold uppercase tracking-wider text-gray-500">Available Cash</div>
              <div className="mt-0.5 font-mono text-sm font-semibold text-emerald-400">
                ₹{Number(portfolio?.available_cash ?? 1000000).toLocaleString('en-IN', { maximumFractionDigits: 2 })}
              </div>
            </div>
            <div className="h-7 w-px bg-[#252d3b]" />
            <div>
              <div className="text-[9px] font-semibold uppercase tracking-wider text-gray-500">Feed</div>
              <div className="mt-0.5 flex items-center gap-1.5 text-xs font-medium text-gray-200">
                <span
                  className={`h-1.5 w-1.5 rounded-full ${
                    marketDataSource === 'UPSTOX LIVE'
                      ? 'bg-emerald-400'
                      : marketDataSource === 'UPSTOX V3'
                      ? 'bg-blue-400'
                      : 'bg-amber-400'
                  }`}
                />
                {marketDataSource}
              </div>
            </div>
          </div>
        </div>
      </div>

      {upstoxStatus && !upstoxStatus.token_configured && (
        <div className="flex items-center gap-2.5 rounded-lg border border-amber-500/30 bg-amber-500/10 px-4 py-2.5 text-xs text-amber-200">
          <ShieldAlert className="h-4 w-4 shrink-0 text-amber-400" />
          <span>
            <strong>Upstox Access Token not set:</strong> Add <code className="rounded bg-black/40 px-1 py-0.5">UPSTOX_ACCESS_TOKEN=...</code> in <code className="rounded bg-black/40 px-1 py-0.5">.env</code> and restart backend to stream live ticks, intraday/historical candles, and option chains across all stocks, FnO, and commodities.
          </span>
        </div>
      )}
      {upstoxStatus?.token_configured && String(upstoxStatus?.last_error || '').includes('401') && (
        <div className="flex items-center gap-2.5 rounded-lg border border-amber-500/30 bg-amber-500/10 px-4 py-2.5 text-xs text-amber-200">
          <ShieldAlert className="h-4 w-4 shrink-0 text-amber-400" />
          <span>
            <strong>Upstox Access Token expired (401 Unauthorized):</strong> Upstox tokens expire daily at 03:30 IST. Live WebSocket ticks are paused and charts/quotes are showing the latest intraday cache. Generate a new token in Upstox Portal, update <code className="rounded bg-black/40 px-1 py-0.5">UPSTOX_ACCESS_TOKEN</code> in <code className="rounded bg-black/40 px-1 py-0.5">.env</code>, and restart the backend for real-time ticks.
          </span>
        </div>
      )}

      {/* Main Workspace Grid */}
      <div className="grid min-w-0 grid-cols-1 gap-3 lg:grid-cols-[minmax(0,1fr)_290px]">
        {/* Right Sidebar: Per-User DB Watchlists & Global Upstox Symbol Search */}
        <div className="order-2 flex h-[420px] flex-col rounded-lg border border-[#252d3b] bg-[#11151d] p-3 lg:sticky lg:top-[76px] lg:order-2 lg:h-[calc(100vh-96px)] lg:min-h-[580px]">
          {/* Watchlist Switcher */}
          <div className="mb-2 flex items-center justify-between gap-1.5">
            <select
              value={activeWatchlist?.id || ''}
              onChange={(e) => setActiveWatchlistId(e.target.value)}
              className="flex-1 rounded border border-[#2A3040] bg-[#0B0E14] px-2 py-1 text-xs font-semibold text-white focus:border-blue-500 focus:outline-none"
            >
              {watchlists.map((w) => (
                <option key={w.id} value={w.id}>
                  {w.name} ({w.items?.length || w.symbols?.length || 0})
                </option>
              ))}
              {watchlists.length === 0 && <option value="">My Watchlist</option>}
            </select>
            <button
              type="button"
              onClick={() => setShowNewWatchlist((s) => !s)}
              title="New Watchlist"
              className="rounded border border-[#2A3040] bg-[#151922] p-1 text-gray-300 hover:text-white"
            >
              <Plus className="h-3.5 w-3.5" />
            </button>
          </div>

          {showNewWatchlist && (
            <form onSubmit={handleCreateWatchlist} className="mb-2 flex gap-1">
              <input
                type="text"
                placeholder="Watchlist name..."
                value={newWatchlistName}
                onChange={(e) => setNewWatchlistName(e.target.value)}
                className="flex-1 rounded border border-[#2A3040] bg-[#0B0E14] px-2 py-1 text-xs text-white focus:outline-none"
              />
              <button type="submit" className="rounded bg-blue-600 px-2 py-1 text-xs font-semibold text-white">
                Add
              </button>
            </form>
          )}

          {/* Global Upstox Search */}
          <div className="flex items-center space-x-2 border-b border-[#2A3040] pb-2">
            <Search className="h-3.5 w-3.5 text-gray-400" />
            <input
              type="text"
              placeholder="Search ALL Upstox NSE/BSE/MCX/FnO..."
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              className="w-full bg-transparent text-xs text-white placeholder-gray-500 focus:outline-none"
            />
            {searchQuery && (
              <button onClick={() => setSearchQuery('')} className="text-gray-500 hover:text-white">
                <X className="h-3.5 w-3.5" />
              </button>
            )}
          </div>

          {/* Segment Filter Pills */}
          <div className="mt-2 flex gap-1 overflow-x-auto pb-1">
            {[
              { code: '', label: 'Watchlist' },
              { code: 'NSE_EQ', label: 'EQ' },
              { code: 'NSE_FO', label: 'F&O' },
              { code: 'MCX_FO', label: 'MCX' },
              { code: 'NSE_INDEX', label: 'IDX' },
            ].map((seg) => (
              <button
                key={seg.label}
                type="button"
                onClick={() => setSegmentFilter(seg.code)}
                className={`rounded px-2 py-0.5 text-[10px] font-semibold transition ${
                  segmentFilter === seg.code
                    ? 'bg-blue-600/25 text-blue-300 border border-blue-500/40'
                    : 'bg-[#151922] text-gray-400 hover:text-white'
                }`}
              >
                {seg.label}
              </button>
            ))}
          </div>

          {/* Watchlist or Search Results List */}
          <div className="mt-2 flex-1 divide-y divide-[#1E2430] overflow-y-auto">
            {isSearching ? (
              instruments.map((inst) => {
                const sym = inst.symbol || inst.trading_symbol;
                const isSelected = sym === selectedSymbol;
                return (
                  <div
                    key={inst.instrument_key || sym}
                    className={`flex items-center justify-between rounded-md px-2 py-2 transition ${
                      isSelected ? 'bg-blue-600/20' : 'hover:bg-[#1E2430]'
                    }`}
                  >
                    <button
                      type="button"
                      onClick={() => selectInstrument(inst)}
                      className="min-w-0 flex-1 text-left"
                    >
                      <div className="truncate text-xs font-bold text-white">{sym}</div>
                      <div className="truncate text-[10px] text-gray-400">
                        {inst.segment} · Lot {inst.lot_size || 1}
                      </div>
                    </button>
                    <button
                      type="button"
                      onClick={() => void handleAddToActiveWatchlist(inst)}
                      title="Add to Watchlist"
                      className="ml-2 rounded border border-[#2A3040] bg-[#0B0E14] p-1 text-gray-400 hover:border-blue-500 hover:text-blue-400"
                    >
                      <Plus className="h-3 w-3" />
                    </button>
                  </div>
                );
              })
            ) : (
              watchlistItems.map((item) => {
                const q = quotes[item.symbol] || (item.instrument_key ? quotes[item.instrument_key] : null);
                const isSelected = item.symbol === selectedSymbol;
                const isPositive = (q?.change || 0) >= 0;
                return (
                  <div
                    key={item.symbol}
                    className={`group flex items-center justify-between rounded-md px-2 py-2 transition ${
                      isSelected ? 'bg-blue-600/20' : 'hover:bg-[#1E2430]'
                    }`}
                  >
                    <button
                      type="button"
                      onClick={() => selectInstrument(item)}
                      className="min-w-0 flex-1 text-left"
                    >
                      <div className="truncate text-xs font-bold text-white">{item.symbol}</div>
                      <div className="truncate text-[10px] text-gray-500">{item.segment || 'NSE_EQ'}</div>
                    </button>
                    <div className="flex items-center gap-2">
                      <div className="text-right">
                        <div className="font-mono text-xs font-bold text-white">
                          {q?.last_price ? `₹${q.last_price.toFixed(2)}` : '---'}
                        </div>
                        <div className={`font-mono text-[10px] ${isPositive ? 'text-emerald-400' : 'text-rose-400'}`}>
                          {isPositive ? '+' : ''}
                          {q?.change_pct?.toFixed(2) || '0.00'}%
                        </div>
                      </div>
                      <button
                        type="button"
                        onClick={() => void handleRemoveFromWatchlist(item.symbol)}
                        title="Remove from watchlist"
                        className="opacity-0 group-hover:opacity-100 text-gray-500 hover:text-rose-400"
                      >
                        <Trash2 className="h-3 w-3" />
                      </button>
                    </div>
                  </div>
                );
              })
            )}
          </div>

          {/* Account Summary Box */}
          <div className="space-y-1 border-t border-[#2A3040] pt-2 font-mono text-[11px]">
            <div className="flex justify-between text-gray-400">
              <span>Net P&L:</span>
              <span className={(portfolio?.net_pnl || 0) >= 0 ? 'text-emerald-400' : 'text-rose-400'}>
                {(portfolio?.net_pnl || 0) >= 0 ? '+' : ''}₹{Number(portfolio?.net_pnl || 0).toFixed(2)}
              </span>
            </div>
            <div className="flex justify-between text-gray-400">
              <span>Margin Used:</span>
              <span className="text-blue-300">
                ₹{Number(portfolio?.invested_amount || 0).toLocaleString('en-IN', { maximumFractionDigits: 0 })}
              </span>
            </div>
          </div>
        </div>

        {/* Left Main Area: Order Bar, Chart & Replay */}
        <div className="order-1 min-w-0 space-y-3 lg:order-1">
          <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-[#252d3b] bg-[#11151d] p-3">
            <div className="flex items-center gap-2">
              <button
                onClick={() => {
                  setOrderModalSide('BUY');
                  setOrderModalType('MARKET');
                  setOrderModalPrice(null);
                  setIsOrderModalOpen(true);
                }}
                className="flex items-center gap-1.5 rounded-md bg-emerald-600 px-4 py-2 text-xs font-bold text-white transition hover:bg-emerald-500"
              >
                <span>BUY</span>
                <span className="font-mono text-[10px] opacity-90">
                  ₹{(currentQuote.last_price || 0).toFixed(2)}
                </span>
              </button>
              <button
                onClick={() => {
                  setOrderModalSide('SELL');
                  setOrderModalType('MARKET');
                  setOrderModalPrice(null);
                  setIsOrderModalOpen(true);
                }}
                className="flex items-center gap-1.5 rounded-md bg-rose-600 px-4 py-2 text-xs font-bold text-white transition hover:bg-rose-500"
              >
                <span>SELL</span>
                <span className="font-mono text-[10px] opacity-90">
                  ₹{(currentQuote.last_price || 0).toFixed(2)}
                </span>
              </button>
            </div>
            <div className="text-[11px] text-gray-400">
              Tip: Right-click chart to place Limit/SL orders, or drag open SL/TP lines directly on chart
            </div>
          </div>

          <div className="h-[calc(100vh-230px)] min-h-[600px] min-w-0">
            <TradingChart
              symbol={selectedSymbol}
              instrumentKey={selectedInstrument.instrument_key}
              exchange={selectedInstrument.exchange || 'NSE'}
              timeframe={timeframe}
              userId={user?.id || null}
              instruments={instruments}
              orders={orders}
              positions={portfolio?.positions || []}
              liveTick={liveTick}
              exchangeClockOffsetSec={exchangeClockOffsetSec}
              replayActive={Boolean(replaySessionId)}
              replayBar={replayBar}
              replayStartAt={replayStartAt}
              selectingReplayStart={selectingReplayStart}
              onReplayStartSelected={(timestamp) => {
                setReplayStartAt(timestamp);
                setSelectingReplayStart(false);
              }}
              onSymbolChange={(sym) => {
                const match = instruments.find((i) => i.symbol?.toUpperCase() === sym.toUpperCase());
                if (match) selectInstrument(match);
                else selectInstrument({ symbol: sym.toUpperCase() });
              }}
              onTimeframeChange={setTimeframe}
              onLastBarUpdate={(bar) => {
                if (replaySessionId || !(bar.close > 0)) return;
                const symUp = bar.symbol.toUpperCase();
                setQuotes((prev) => {
                  const existing = prev[symUp] || (bar.instrumentKey ? prev[bar.instrumentKey] : null);
                  const existingTs = existing?.timestamp ? Math.floor(Date.parse(existing.timestamp) / 1000) : 0;
                  if (existing && existing.last_price > 0 && existingTs >= (bar.timestamp || 0)) {
                    return prev;
                  }
                  const prevClose = existing?.close || bar.open || bar.close;
                  const chg = bar.close - prevClose;
                  const chgPct = prevClose ? (chg / prevClose) * 100 : 0;
                  const nextQ = {
                    ...(existing || {}),
                    symbol: symUp,
                    instrument_key: bar.instrumentKey || existing?.instrument_key,
                    last_price: bar.close,
                    close: prevClose,
                    change: chg,
                    change_pct: chgPct,
                    timestamp: bar.timestamp ? new Date(bar.timestamp * 1000).toISOString() : existing?.timestamp,
                  };
                  return {
                    ...prev,
                    [symUp]: nextQ,
                    ...(bar.instrumentKey ? { [bar.instrumentKey]: nextQ } : {}),
                  };
                });
              }}
              onModifyOrder={handleModifyOrder}
              onCancelOrder={handleCancelOrder}
              onClosePosition={handleClosePosition}
              onUpdateBracket={handleUpdateBracket}
              onChartOrderRequest={(req) => {
                setOrderModalSide(req.side);
                setOrderModalType(req.orderType);
                setOrderModalPrice(req.price ?? null);
                setIsOrderModalOpen(true);
              }}
            />
          </div>

          {/* Optional Bar Replay over Upstox Historical Candles */}
          <ReplayControls
            currentSymbol={selectedInstrument.instrument_key || selectedSymbol}
            timeframe={timeframe}
            selectedStartAt={replayStartAt}
            onPickStart={setSelectingReplayStart}
            onClearStart={() => setReplayStartAt(null)}
            onReplayTimestamp={setReplayTimestamp}
            onReplayStart={(sessionId, firstTimestamp) => {
              setReplayBar(null);
              if (firstTimestamp) setReplayStartAt(firstTimestamp);
              setReplaySessionId(sessionId);
            }}
            onReplayStop={() => {
              setReplaySessionId(null);
              setReplayTimestamp(null);
              setReplayBar(null);
            }}
          />
          <ReplayAlertsPanel
            symbol={selectedSymbol}
            replaySessionId={replaySessionId}
            price={replayBar?.close || currentQuote.last_price || 0}
            timestamp={replayBar?.timestamp || replayTimestamp}
          />
        </div>
      </div>

      {/* Bottom Terminal Tabs */}
      <div className="overflow-hidden rounded-lg border border-[#252d3b] bg-[#11151d]">
        <div className="flex border-b border-[#2A3040] bg-[#0B0E14] text-xs">
          {(['POSITIONS', 'ORDERS', 'TRADES'] as const).map((tab) => (
            <button
              key={tab}
              onClick={() => setActiveTab(tab)}
              className={`px-4 py-2.5 font-bold transition ${
                activeTab === tab
                  ? 'border-b-2 border-blue-500 bg-[#151922] text-blue-400'
                  : 'text-gray-400 hover:text-white'
              }`}
            >
              {tab === 'POSITIONS' && `Open Positions (${portfolio?.positions?.length || 0})`}
              {tab === 'ORDERS' && `Orders (${orders.length})`}
              {tab === 'TRADES' && `Trade Executions & Taxes (${trades.length})`}
            </button>
          ))}
        </div>

        <div className="overflow-x-auto p-3">
          {activeTab === 'POSITIONS' && (
            <table className="w-full text-left font-mono text-xs">
              <thead>
                <tr className="border-b border-[#2A3040] text-gray-400">
                  <th className="pb-2">Symbol</th>
                  <th className="pb-2">Product</th>
                  <th className="pb-2">Qty</th>
                  <th className="pb-2">Avg Price</th>
                  <th className="pb-2">LTP</th>
                  <th className="pb-2">Unrealized P&L</th>
                  <th className="pb-2 text-right">Chart SL/TP & Exit</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#1E2430]">
                {portfolio?.positions?.length ? (
                  portfolio.positions.map((p: any) => {
                    const isProfitable = p.unrealized_pnl >= 0;
                    return (
                      <tr key={p.id}>
                        <td className="py-2 font-bold text-white">{p.symbol}</td>
                        <td className="py-2 text-blue-300">{p.product_type || 'CNC'}</td>
                        <td className={`py-2 font-bold ${p.quantity > 0 ? 'text-emerald-400' : 'text-rose-400'}`}>
                          {p.quantity > 0 ? `+${p.quantity} (LONG)` : `${p.quantity} (SHORT)`}
                        </td>
                        <td className="py-2 text-gray-200">₹{p.average_buy_price.toFixed(2)}</td>
                        <td className="py-2 text-gray-200">₹{p.current_price.toFixed(2)}</td>
                        <td className={`py-2 font-bold ${isProfitable ? 'text-emerald-400' : 'text-rose-400'}`}>
                          {isProfitable ? '+' : ''}₹{p.unrealized_pnl.toFixed(2)}
                        </td>
                        <td className="py-2 text-right space-x-2">
                          <button
                            onClick={() => {
                              const ref = p.current_price || p.average_buy_price;
                              const activeSL = orders.find(
                                (o) =>
                                  o.status === 'PENDING' &&
                                  o.symbol?.toUpperCase() === p.symbol?.toUpperCase() &&
                                  (o.product_type || 'CNC').toUpperCase() === (p.product_type || 'CNC').toUpperCase() &&
                                  (o.order_role || '').toUpperCase() === 'SL'
                              );
                              const activeTP = orders.find(
                                (o) =>
                                  o.status === 'PENDING' &&
                                  o.symbol?.toUpperCase() === p.symbol?.toUpperCase() &&
                                  (o.product_type || 'CNC').toUpperCase() === (p.product_type || 'CNC').toUpperCase() &&
                                  (o.order_role || '').toUpperCase() === 'TP'
                              );
                              setBracketTargetPos(p);
                              if (activeSL) {
                                setBracketSLEnabled(true);
                                setBracketSL(Number(activeSL.stop_price || activeSL.limit_price || ref).toFixed(2));
                                setBracketSLMode(activeSL.limit_price ? 'LIMIT' : 'MARKET');
                                setBracketSLLimit(activeSL.limit_price ? Number(activeSL.limit_price).toFixed(2) : '');
                              } else {
                                setBracketSLEnabled(true);
                                setBracketSL((ref * (p.quantity > 0 ? 0.99 : 1.01)).toFixed(2));
                                setBracketSLMode('MARKET');
                                setBracketSLLimit('');
                              }
                              if (activeTP) {
                                setBracketTPEnabled(true);
                                setBracketTP(Number(activeTP.limit_price || activeTP.stop_price || ref).toFixed(2));
                                setBracketTPMode(activeTP.stop_price ? 'MARKET' : 'LIMIT');
                              } else {
                                setBracketTPEnabled(false);
                                setBracketTP((ref * (p.quantity > 0 ? 1.02 : 0.98)).toFixed(2));
                                setBracketTPMode('LIMIT');
                              }
                            }}
                            className="inline-flex items-center gap-1 rounded border border-blue-500/40 bg-blue-500/15 px-2 py-1 text-[10px] text-blue-300 hover:bg-blue-500/25"
                          >
                            <SlidersHorizontal className="h-3 w-3" /> SL / TP
                          </button>
                          <button
                            onClick={() => void handleClosePosition(p.id)}
                            className="rounded border border-rose-500/40 bg-rose-500/15 px-2 py-1 text-[10px] text-rose-300 hover:bg-rose-500/25"
                          >
                            Square Off
                          </button>
                        </td>
                      </tr>
                    );
                  })
                ) : (
                  <tr>
                    <td colSpan={7} className="py-4 text-center font-sans text-gray-500">
                      No open positions. Use BUY / SELL or Option Chain to place simulated paper trades.
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          )}

          {activeTab === 'ORDERS' && (
            <table className="w-full text-left font-mono text-xs">
              <thead>
                <tr className="border-b border-[#2A3040] text-gray-400">
                  <th className="pb-2">Time</th>
                  <th className="pb-2">Symbol</th>
                  <th className="pb-2">Prod/Role</th>
                  <th className="pb-2">Side</th>
                  <th className="pb-2">Type</th>
                  <th className="pb-2">Qty</th>
                  <th className="pb-2">Price / Trig</th>
                  <th className="pb-2">Status</th>
                  <th className="pb-2">Charges</th>
                  <th className="pb-2 text-right">Action</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#1E2430]">
                {orders.length ? (
                  orders.slice(0, 20).map((o: any) => (
                    <tr key={o.id}>
                      <td className="py-2 text-gray-400">{new Date(o.created_at).toLocaleTimeString()}</td>
                      <td className="py-2 font-bold text-white">{o.symbol}</td>
                      <td className="py-2 text-gray-300">{o.product_type || 'CNC'} · {o.order_role || 'ENTRY'}</td>
                      <td className={`py-2 font-bold ${o.side === 'BUY' ? 'text-emerald-400' : 'text-rose-400'}`}>{o.side}</td>
                      <td className="py-2 text-gray-300">{o.order_type}</td>
                      <td className="py-2 text-gray-200">{o.quantity}</td>
                      <td className="py-2 text-gray-200">
                        ₹{Number(o.average_price || o.limit_price || o.stop_price || 0).toFixed(2)}
                      </td>
                      <td className={`py-2 font-semibold ${o.status === 'FILLED' ? 'text-emerald-400' : o.status === 'PENDING' ? 'text-amber-300' : 'text-rose-400'}`}>
                        {o.status}
                      </td>
                      <td className="py-2 text-gray-300">₹{Number(o.charges || 0).toFixed(2)}</td>
                      <td className="py-2 text-right">
                        {o.status === 'PENDING' && (
                          <button
                            onClick={() => void handleCancelOrder(o.id)}
                            className="rounded border border-rose-500/30 bg-rose-500/10 px-2 py-0.5 text-[10px] text-rose-300 hover:bg-rose-500/20"
                          >
                            Cancel
                          </button>
                        )}
                      </td>
                    </tr>
                  ))
                ) : (
                  <tr>
                    <td colSpan={10} className="py-4 text-center font-sans text-gray-500">
                      No orders submitted yet.
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          )}

          {activeTab === 'TRADES' && (
            <div className="space-y-4">
              {/* Totals Strip */}
              {tradeSummary?.totals && (
                <div className="grid grid-cols-2 sm:grid-cols-5 gap-2 rounded-lg border border-[#252d3b] bg-[#0B0E14] p-2.5 font-mono text-[11px]">
                  <div>
                    <div className="text-[10px] text-gray-500">Gross Closed P&L</div>
                    <div className={tradeSummary.totals.gross_realized_pnl >= 0 ? 'font-bold text-emerald-400' : 'font-bold text-rose-400'}>
                      {tradeSummary.totals.gross_realized_pnl >= 0 ? '+' : ''}₹{Number(tradeSummary.totals.gross_realized_pnl || 0).toFixed(2)}
                    </div>
                  </div>
                  <div>
                    <div className="text-[10px] text-gray-500">Total Brokerage</div>
                    <div className="font-semibold text-amber-300">₹{Number(tradeSummary.totals.total_brokerage || 0).toFixed(2)}</div>
                  </div>
                  <div>
                    <div className="text-[10px] text-gray-500">Total Statutory Taxes</div>
                    <div className="font-semibold text-amber-300">₹{Number(tradeSummary.totals.total_taxes || 0).toFixed(2)}</div>
                  </div>
                  <div>
                    <div className="text-[10px] text-gray-500">Net Realized P&L</div>
                    <div className={tradeSummary.totals.net_realized_pnl >= 0 ? 'font-bold text-emerald-400' : 'font-bold text-rose-400'}>
                      {tradeSummary.totals.net_realized_pnl >= 0 ? '+' : ''}₹{Number(tradeSummary.totals.net_realized_pnl || 0).toFixed(2)}
                    </div>
                  </div>
                  <div>
                    <div className="text-[10px] text-gray-500">Total Net P&L (Incl. MTM)</div>
                    <div className={tradeSummary.totals.net_total_pnl >= 0 ? 'font-bold text-emerald-400' : 'font-bold text-rose-400'}>
                      {tradeSummary.totals.net_total_pnl >= 0 ? '+' : ''}₹{Number(tradeSummary.totals.net_total_pnl || 0).toFixed(2)}
                    </div>
                  </div>
                </div>
              )}

              {/* Matched Closed Round-Trips (Exact Buy Price -> Sell Price + Brokerage & Taxes) */}
              {tradeSummary?.closed_trades?.length > 0 && (
                <div>
                  <div className="mb-1.5 text-[11px] font-semibold uppercase tracking-wider text-blue-300">
                    Closed Trade P&L (Buy vs Sell Matched · Net After Brokerage & Taxes)
                  </div>
                  <table className="w-full text-left font-mono text-xs">
                    <thead>
                      <tr className="border-b border-[#2A3040] text-gray-400">
                        <th className="pb-2">Symbol</th>
                        <th className="pb-2">Prod / Dir</th>
                        <th className="pb-2">Qty</th>
                        <th className="pb-2">Bought @</th>
                        <th className="pb-2">Sold @</th>
                        <th className="pb-2">Gross P&L</th>
                        <th className="pb-2">Brokerage + Taxes</th>
                        <th className="pb-2">Net P&L</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-[#1E2430]">
                      {tradeSummary.closed_trades.map((ct: any, idx: number) => {
                        const cb = ct.charge_breakdown || {};
                        return (
                          <tr key={`${ct.symbol}-${idx}`}>
                            <td className="py-2 font-bold text-white">{ct.symbol}</td>
                            <td className="py-2 text-blue-300">
                              {ct.product_type} · <span className={ct.direction === 'LONG' ? 'text-emerald-400' : 'text-rose-400'}>{ct.direction}</span>
                            </td>
                            <td className="py-2 text-gray-200">{ct.quantity}</td>
                            <td className="py-2 text-emerald-300">
                              <div>₹{Number(ct.buy_price).toFixed(2)}</div>
                              <div className="text-[10px] text-gray-500">{ct.buy_time ? new Date(ct.buy_time).toLocaleTimeString() : ''}</div>
                            </td>
                            <td className="py-2 text-rose-300">
                              <div>₹{Number(ct.sell_price).toFixed(2)}</div>
                              <div className="text-[10px] text-gray-500">{ct.sell_time ? new Date(ct.sell_time).toLocaleTimeString() : ''}</div>
                            </td>
                            <td className={`py-2 font-semibold ${ct.gross_pnl >= 0 ? 'text-emerald-400' : 'text-rose-400'}`}>
                              {ct.gross_pnl >= 0 ? '+' : ''}₹{Number(ct.gross_pnl).toFixed(2)}
                            </td>
                            <td className="py-2 text-amber-300">
                              <div>-₹{Number(ct.total_charges).toFixed(2)}</div>
                              <div className="text-[10px] text-gray-400">
                                Brok ₹{Number(cb.brokerage || 0).toFixed(2)} · STT ₹{Number(cb.stt_ctt || 0).toFixed(2)} · Txn ₹{Number(cb.exchange_txn || 0).toFixed(2)} · Stamp ₹{Number(cb.stamp_duty || 0).toFixed(2)} · GST ₹{Number(cb.gst || 0).toFixed(2)}
                              </div>
                            </td>
                            <td className={`py-2 font-bold ${ct.net_pnl >= 0 ? 'text-emerald-400' : 'text-rose-400'}`}>
                              {ct.net_pnl >= 0 ? '+' : ''}₹{Number(ct.net_pnl).toFixed(2)}
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              )}

              {/* All Raw Order Executions */}
              <div>
                <div className="mb-1.5 text-[11px] font-semibold uppercase tracking-wider text-gray-400">
                  Executed Order Legs ({trades.length})
                </div>
                <table className="w-full text-left font-mono text-xs">
                  <thead>
                    <tr className="border-b border-[#2A3040] text-gray-400">
                      <th className="pb-2">Time</th>
                      <th className="pb-2">Symbol</th>
                      <th className="pb-2">Prod</th>
                      <th className="pb-2">Side</th>
                      <th className="pb-2">Qty</th>
                      <th className="pb-2">Exec Price</th>
                      <th className="pb-2">Brok / STT / Tax</th>
                      <th className="pb-2">Leg Net P&L</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[#1E2430]">
                    {trades.length ? (
                      trades.slice(0, 30).map((t: any) => {
                        const cb = t.charge_breakdown;
                        return (
                          <tr key={t.id}>
                            <td className="py-2 text-gray-400">{new Date(t.executed_at).toLocaleTimeString()}</td>
                            <td className="py-2 font-bold text-white">{t.symbol}</td>
                            <td className="py-2 text-blue-300">{t.product_type || 'CNC'}</td>
                            <td className={`py-2 font-bold ${t.side === 'BUY' ? 'text-emerald-400' : 'text-rose-400'}`}>{t.side}</td>
                            <td className="py-2 text-gray-200">{t.quantity}</td>
                            <td className="py-2 text-gray-200">₹{t.price.toFixed(2)}</td>
                            <td className="py-2 text-amber-300" title={cb ? JSON.stringify(cb) : ''}>
                              ₹{t.charges.toFixed(2)}
                              {cb && (
                                <span className="ml-1 text-[10px] text-gray-400">
                                  (B:{cb.brokerage} · STT:{cb.stt_ctt} · Txn:{cb.exchange_txn} · Stamp:{cb.stamp_duty} · GST:{cb.gst})
                                </span>
                              )}
                            </td>
                            <td className={`py-2 font-bold ${t.realized_pnl >= 0 ? 'text-emerald-400' : 'text-rose-400'}`}>
                              {t.realized_pnl > 0 ? '+' : ''}₹{t.realized_pnl.toFixed(2)}
                            </td>
                          </tr>
                        );
                      })
                    ) : (
                      <tr>
                        <td colSpan={8} className="py-4 text-center font-sans text-gray-500">
                          No trade executions recorded yet.
                        </td>
                      </tr>
                    )}
                  </tbody>
                </table>
              </div>
            </div>
          )}
        </div>
      </div>

      {/* Bracket SL / TP Quick Editor Modal */}
      {bracketTargetPos && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4 backdrop-blur-sm">
          <form
            onSubmit={handleSaveBracketModal}
            className="w-full max-w-md space-y-4 rounded-xl border border-[#2A3040] bg-[#151922] p-5"
          >
            <div className="flex items-center justify-between">
              <div>
                <h3 className="text-sm font-bold text-white">
                  Protective SL & TP ({bracketTargetPos.symbol} · {bracketTargetPos.product_type})
                </h3>
                <p className="text-[11px] font-mono text-gray-400">
                  LTP ₹{Number(bracketTargetPos.current_price || bracketTargetPos.average_buy_price).toFixed(2)} · Entry ₹{Number(bracketTargetPos.average_buy_price).toFixed(2)}
                </p>
              </div>
              <button type="button" onClick={() => setBracketTargetPos(null)} className="text-gray-400 hover:text-white">
                <X className="h-4 w-4" />
              </button>
            </div>

            {/* Independent Stop Loss Section */}
            <div className="rounded-lg border border-rose-500/30 bg-[#0B0E14] p-3 space-y-2">
              <div className="flex items-center justify-between gap-2">
                <label className="flex items-center gap-2 cursor-pointer text-xs font-semibold text-rose-400">
                  <input
                    type="checkbox"
                    checked={bracketSLEnabled}
                    onChange={(e) => setBracketSLEnabled(e.target.checked)}
                    className="rounded border-gray-600 bg-[#151922] text-rose-500"
                  />
                  <span>Enable Stop Loss (SL)</span>
                </label>
                {bracketSLEnabled && (
                  <div className="flex rounded border border-[#2A3040] overflow-hidden text-[10px]">
                    {(['MARKET', 'LIMIT'] as const).map((mode) => (
                      <button
                        key={mode}
                        type="button"
                        onClick={() => setBracketSLMode(mode)}
                        className={`px-2 py-0.5 font-semibold ${
                          bracketSLMode === mode ? 'bg-rose-600 text-white' : 'bg-[#151922] text-gray-400'
                        }`}
                      >
                        {mode === 'MARKET' ? 'SL-M (Market+Slippage)' : 'SL-L (Limit)'}
                      </button>
                    ))}
                  </div>
                )}
              </div>
              {bracketSLEnabled && (
                <div className={`grid gap-2 ${bracketSLMode === 'LIMIT' ? 'grid-cols-2' : 'grid-cols-1'}`}>
                  <div>
                    <label className="mb-1 block text-[11px] text-gray-400">Trigger Price (₹)</label>
                    <input
                      type="number"
                      step="any"
                      inputMode="decimal"
                      value={bracketSL}
                      onChange={(e) => setBracketSL(e.target.value)}
                      placeholder="e.g. 420"
                      className="w-full rounded-lg border border-rose-500/30 bg-[#151922] px-3 py-1.5 font-mono text-sm text-white focus:outline-none focus:border-rose-400"
                    />
                  </div>
                  {bracketSLMode === 'LIMIT' && (
                    <div>
                      <label className="mb-1 block text-[11px] text-gray-400">Limit Price (₹)</label>
                      <input
                        type="number"
                        step="any"
                        inputMode="decimal"
                        value={bracketSLLimit}
                        onChange={(e) => setBracketSLLimit(e.target.value)}
                        placeholder={bracketSL || 'Limit cap'}
                        className="w-full rounded-lg border border-rose-500/30 bg-[#151922] px-3 py-1.5 font-mono text-sm text-white focus:outline-none focus:border-rose-400"
                      />
                    </div>
                  )}
                </div>
              )}
            </div>

            {/* Independent Target Profit Section */}
            <div className="rounded-lg border border-emerald-500/30 bg-[#0B0E14] p-3 space-y-2">
              <div className="flex items-center justify-between gap-2">
                <label className="flex items-center gap-2 cursor-pointer text-xs font-semibold text-emerald-400">
                  <input
                    type="checkbox"
                    checked={bracketTPEnabled}
                    onChange={(e) => setBracketTPEnabled(e.target.checked)}
                    className="rounded border-gray-600 bg-[#151922] text-emerald-500"
                  />
                  <span>Enable Target Profit (TP)</span>
                </label>
                {bracketTPEnabled && (
                  <div className="flex rounded border border-[#2A3040] overflow-hidden text-[10px]">
                    {(['LIMIT', 'MARKET'] as const).map((mode) => (
                      <button
                        key={mode}
                        type="button"
                        onClick={() => setBracketTPMode(mode)}
                        className={`px-2 py-0.5 font-semibold ${
                          bracketTPMode === mode ? 'bg-emerald-600 text-white' : 'bg-[#151922] text-gray-400'
                        }`}
                      >
                        {mode === 'LIMIT' ? 'Limit (Exact)' : 'Market (w/ Slippage)'}
                      </button>
                    ))}
                  </div>
                )}
              </div>
              {bracketTPEnabled && (
                <div>
                  <label className="mb-1 block text-[11px] text-gray-400">Target Price (₹)</label>
                  <input
                    type="number"
                    step="any"
                    inputMode="decimal"
                    value={bracketTP}
                    onChange={(e) => setBracketTP(e.target.value)}
                    placeholder="e.g. 435"
                    className="w-full rounded-lg border border-emerald-500/30 bg-[#151922] px-3 py-1.5 font-mono text-sm text-white focus:outline-none focus:border-emerald-400"
                  />
                </div>
              )}
            </div>

            <button type="submit" className="w-full rounded-lg bg-blue-600 py-2 text-xs font-bold text-white hover:bg-blue-500">
              Save & Plot Selected Lines on Chart
            </button>
          </form>
        </div>
      )}

      {/* Simulated Order Ticket */}
      <OrderModal
        isOpen={isOrderModalOpen}
        onClose={() => setIsOrderModalOpen(false)}
        symbol={selectedSymbol}
        instrument={selectedInstrument}
        lastPrice={currentQuote.last_price || 100}
        availableCash={portfolio?.available_cash || 1000000}
        onOrderSuccess={refreshUserData}
        initialSide={orderModalSide}
        initialOrderType={orderModalType}
        initialPrice={orderModalPrice}
        replaySessionId={replaySessionId}
      />

      {/* FnO Option Chain Modal */}
      <OptionChainModal
        isOpen={isOptionChainOpen}
        onClose={() => setIsOptionChainOpen(false)}
        onSelectContract={(c) => {
          setSelectedInstrument({
            symbol: c.symbol,
            instrument_key: c.instrument_key,
            exchange: c.exchange,
            segment: c.segment,
            instrument_type: c.instrument_type,
            lot_size: c.lot_size,
          });
          if (c.ltp) {
            setQuotes((prev) => ({
              ...prev,
              [c.symbol]: { symbol: c.symbol, last_price: c.ltp, change: 0, change_pct: 0 },
              [c.instrument_key]: { symbol: c.symbol, last_price: c.ltp, change: 0, change_pct: 0 },
            }));
          }
          if (c.action === 'BUY' || c.action === 'SELL') {
            setOrderModalSide(c.action);
            setOrderModalType('MARKET');
            setOrderModalPrice(c.ltp ?? null);
            setIsOrderModalOpen(true);
          }
        }}
      />
    </div>
  );
}
