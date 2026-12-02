'use client';

import React, { useEffect, useRef, useState } from 'react';
import type { Bar, BarsRequest, DataFeed } from 'openalgo-charts';
import type { Widget } from 'openalgo-charts/widget';
import type { Order as ChartOrder, Position as ChartPosition, TradeController } from 'openalgo-charts/trade';
import { api } from '@/lib/api';
import {
  approximateIntervalSeconds,
  bucketLiveBarTime,
  IST_OFFSET_SECONDS,
} from '@/lib/candleCountdown';
import { BarCountdownPrimitive } from '@/lib/barCountdownPrimitive';

type Instrument = {
  symbol: string;
  instrument_key?: string;
  exchange: string;
  name: string;
  tick_size?: number;
};

type ReplayBar = { timestamp: string; open: number; high: number; low: number; close: number; volume: number };

export type LiveTick = {
  symbol: string;
  instrument_key?: string;
  price: number;
  timestamp?: string;
  volume?: number;
};

interface TradingChartProps {
  symbol: string;
  instrumentKey?: string;
  exchange?: string;
  timeframe: string;
  userId?: string | null;
  instruments: Instrument[];
  orders?: any[];
  positions?: any[];
  liveTick?: LiveTick | null;
  replayActive?: boolean;
  replayBar?: ReplayBar | null;
  replayStartAt?: string | null;
  selectingReplayStart?: boolean;
  onReplayStartSelected?: (timestamp: string) => void;
  onSymbolChange?: (symbol: string) => void;
  onTimeframeChange?: (timeframe: string) => void;
  onModifyOrder?: (orderId: string, newPrice: number) => Promise<void> | void;
  onCancelOrder?: (orderId: string) => Promise<void> | void;
  onClosePosition?: (positionId: string) => Promise<void> | void;
  onUpdateBracket?: (positionId: string, role: 'SL' | 'TP', newPrice: number) => Promise<void> | void;
  onChartOrderRequest?: (req: { side: 'BUY' | 'SELL'; orderType: 'MARKET' | 'LIMIT' | 'STOP_LOSS'; price?: number | null }) => void;
  onLastBarUpdate?: (bar: { symbol: string; instrumentKey?: string; close: number; open?: number; timestamp?: number }) => void;
  exchangeClockOffsetSec?: number;
}

const INTERVALS = ['1m', '2m', '3m', '5m', '10m', '15m', '30m', '45m', '1h', '4h', '1d', '1w', '1mo'];

function formatChartPrice(price: number): string {
  if (!Number.isFinite(price)) return '0.00';
  return price.toFixed(2);
}

function toUtcSeconds(timestamp: string): number {
  const normalized = timestamp.trim().replace(' ', 'T');
  const hasOffset = /(?:Z|[+-]\d{2}:?\d{2})$/i.test(normalized);
  if (hasOffset) return Math.floor(Date.parse(normalized) / 1000);
  const match = normalized.match(/^(\d{4})-(\d{2})-(\d{2})(?:T(\d{2}):(\d{2})(?::(\d{2}))?)?/);
  if (!match) return Math.floor(Date.parse(normalized) / 1000);
  const [, year, month, day, hour = '0', minute = '0', second = '0'] = match;
  return Math.floor(Date.UTC(+year, +month - 1, +day, +hour, +minute, +second) / 1000) - IST_OFFSET_SECONDS;
}

function istDate(utcSeconds: number): string {
  return new Date((utcSeconds + IST_OFFSET_SECONDS) * 1000).toISOString().slice(0, 10);
}

function utcSecondsToIstTimestamp(utcSeconds: number): string {
  return new Date((utcSeconds + IST_OFFSET_SECONDS) * 1000).toISOString().slice(0, 19).replace('T', ' ');
}

function snapTick(price: number, tickSize = 0.05): number {
  const step = tickSize > 0 ? tickSize : 0.05;
  return Math.round(Math.round(price / step) * step * 100) / 100;
}

function makeAlgoSphereFeed(
  getLookupKey: (sym: string) => string,
  getNowUtcSec: () => number,
  onEmptyData?: (isEmpty: boolean) => void
): DataFeed {
  const latestHistoryCache = new Map<string, Bar[]>();
  const emptyHistoryUntil = new Map<string, number>();
  return {
    async getBars(request: BarsRequest): Promise<Bar[]> {
      const now = Math.floor(getNowUtcSec());
      const to = request.to ?? now;
      const lookback = Math.max(300, request.countBack || 800);
      const from = request.from ?? to - approximateIntervalSeconds(request.interval) * lookback;
      const interval = request.interval.toLowerCase();
      const lookup = getLookupKey(request.symbol);
      const historyKey = `${lookup}:${interval}`;
      const emptyExp = emptyHistoryUntil.get(historyKey);
      if (emptyExp && Date.now() < emptyExp) {
        onEmptyData?.(true);
        return [];
      }

      const rows = await api.getCandles(lookup, interval, istDate(from), istDate(to), 50000);
      if (request.signal?.aborted) return [];
      const bars = rows
        .map((row: ReplayBar) => ({
          time: toUtcSeconds(row.timestamp),
          open: row.open,
          high: row.high,
          low: row.low,
          close: row.close,
          volume: row.volume,
        }))
        .filter((bar: Bar) => bar.time <= to);

      if (bars.length === 0 && to >= now - 2 * 86400) {
        const cached = latestHistoryCache.get(historyKey);
        if (cached?.length) {
          onEmptyData?.(false);
          return cached.filter((bar) => bar.time <= to);
        }
        const latestRows = await api.getCandles(lookup, interval, undefined, undefined, lookback);
        if (request.signal?.aborted) return [];
        const latestBars = latestRows
          .map((row: ReplayBar) => ({
            time: toUtcSeconds(row.timestamp),
            open: row.open,
            high: row.high,
            low: row.low,
            close: row.close,
            volume: row.volume,
          }))
          .filter((bar: Bar) => bar.time <= to);
        if (latestBars.length) {
          latestHistoryCache.set(historyKey, latestBars);
          onEmptyData?.(false);
        } else {
          emptyHistoryUntil.set(historyKey, Date.now() + 15000);
          onEmptyData?.(true);
        }
        return latestBars;
      }
      if (bars.length > 0) onEmptyData?.(false);
      return bars.filter((bar) => bar.time >= from);
    },
  };
}

export default function TradingChart({
  symbol,
  instrumentKey,
  exchange = 'NSE',
  timeframe,
  userId = null,
  instruments,
  orders = [],
  positions = [],
  liveTick = null,
  replayActive = false,
  replayBar = null,
  replayStartAt = null,
  selectingReplayStart = false,
  onReplayStartSelected,
  onSymbolChange,
  onTimeframeChange,
  onModifyOrder,
  onCancelOrder,
  onClosePosition,
  onUpdateBracket,
  onChartOrderRequest,
  onLastBarUpdate,
  exchangeClockOffsetSec = 0,
}: TradingChartProps) {
  const hostRef = useRef<HTMLDivElement>(null);
  const widgetRef = useRef<Widget | null>(null);
  const tradeCtrlRef = useRef<TradeController | null>(null);
  const countdownRef = useRef<BarCountdownPrimitive | null>(null);
  const liveBarRef = useRef<Bar | null>(null);
  const latestProps = useRef({
    symbol,
    instrumentKey,
    exchange,
    timeframe,
    userId,
    instruments,
    orders,
    positions,
    replayActive,
    replayStartAt,
    selectingReplayStart,
    onReplayStartSelected,
    onSymbolChange,
    onTimeframeChange,
    onModifyOrder,
    onCancelOrder,
    onClosePosition,
    onUpdateBracket,
    onChartOrderRequest,
    onLastBarUpdate,
    exchangeClockOffsetSec,
  });
  const lastReplayKey = useRef<string | null>(null);
  const wasReplaying = useRef(false);
  const [ready, setReady] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [emptyData, setEmptyData] = useState(false);

  latestProps.current = {
    symbol,
    instrumentKey,
    exchange,
    timeframe,
    userId,
    instruments,
    orders,
    positions,
    replayActive,
    replayStartAt,
    selectingReplayStart,
    onReplayStartSelected,
    onSymbolChange,
    onTimeframeChange,
    onModifyOrder,
    onCancelOrder,
    onClosePosition,
    onUpdateBracket,
    onChartOrderRequest,
    onLastBarUpdate,
    exchangeClockOffsetSec,
  };

  useEffect(() => {
    let cancelled = false;
    let cleanup: (() => void) | undefined;
    let disposeIntervals: Array<() => void> = [];
    let saveTimer: number | null = null;

    setReady(false);
    setError(null);

    async function mount() {
      if (!hostRef.current) return;
      try {
        const [{ createWidget }, indicators, transforms, chartCore, tradeTier] = await Promise.all([
          import('openalgo-charts/widget'),
          import('openalgo-charts/indicators'),
          import('openalgo-charts/transform'),
          import('openalgo-charts'),
          import('openalgo-charts/trade'),
        ]);
        void indicators;
        void transforms;
        if (cancelled || !hostRef.current) return;

        disposeIntervals = [
          chartCore.registerInterval({ code: '1mo', bucketing: { mode: 'calendar', unit: 'month', timezone: 'Asia/Kolkata' } }),
        ];

        const lookupKeyForSymbol = (sym: string) => {
          if (sym.toUpperCase() === latestProps.current.symbol.toUpperCase() && latestProps.current.instrumentKey) {
            return latestProps.current.instrumentKey;
          }
          const match = latestProps.current.instruments.find(
            (i) => i.symbol.toUpperCase() === sym.toUpperCase() || i.instrument_key === sym
          );
          return match?.instrument_key || sym;
        };

        const persistNamespace = latestProps.current.userId
          ? `algosphere-terminal-${latestProps.current.userId}`
          : false;

        const defaultRailFavorites = ['measure', 'price-range', 'long-position', 'short-position'];
        if (persistNamespace && typeof window !== 'undefined') {
          try {
            for (let i = 0; i < window.localStorage.length; i++) {
              const railKey = window.localStorage.key(i);
              if (!railKey || !railKey.includes(persistNamespace) || !railKey.endsWith(':rail')) continue;
              const rawRail = window.localStorage.getItem(railKey);
              if (!rawRail) continue;
              const parsedRail = JSON.parse(rawRail);
              if (parsedRail && typeof parsedRail === 'object') {
                const existingFavs: string[] = Array.isArray(parsedRail.favorites) ? parsedRail.favorites : [];
                const mergedFavs = Array.from(new Set([...defaultRailFavorites, ...existingFavs]));
                window.localStorage.setItem(railKey, JSON.stringify({ ...parsedRail, favorites: mergedFavs }));
              }
            }
          } catch {
            /* ignore localStorage rail prefs access failure */
          }
        }

        const getExchangeNowUtcSec = () => Date.now() / 1000 + latestProps.current.exchangeClockOffsetSec;

        const widget = createWidget(hostRef.current, {
          feed: makeAlgoSphereFeed(
            lookupKeyForSymbol,
            getExchangeNowUtcSec,
            (isEmpty) => {
              if (!cancelled) setEmptyData(isEmpty);
            }
          ),
          symbol: latestProps.current.symbol,
          exchange: latestProps.current.exchange,
          interval: latestProps.current.timeframe,
          intervals: INTERVALS,
          theme: 'dark',
          timezone: 'Asia/Kolkata',
          locale: 'en-IN',
          now: () => Date.now() + latestProps.current.exchangeClockOffsetSec * 1000,
          axisChrome: { barCountdown: false, clock: getExchangeNowUtcSec },
          rail: { favorites: defaultRailFavorites },
          priceAxisWidth: 82,
          priceFormatter: formatChartPrice,
          priceScale: { minPrecision: 2 },
          lookbackBars: 800,
          loading: { timeoutMs: 25000, maxEmptyPages: 1 },
          navigation: { mousePan: 'both', defaultVisibleBars: 180 },
          persist: persistNamespace,
          drawingScope: 'instrument',
          mobile: 'auto',
          fullscreen: true,
          symbolSearch: async (request) => {
            const normalized = request.trim();
            try {
              const found = await api.searchUpstoxInstruments(normalized, undefined, 25);
              return found.map((item: any) => ({
                symbol: item.trading_symbol || item.symbol || item.name,
                exchange: item.exchange || 'NSE',
                name: `${item.name} (${item.segment})`,
              }));
            } catch {
              const lc = normalized.toLowerCase();
              return latestProps.current.instruments
                .filter((item) => item.symbol.toLowerCase().includes(lc) || item.name.toLowerCase().includes(lc))
                .slice(0, 20)
                .map((item) => ({ symbol: item.symbol, exchange: item.exchange, name: item.name }));
            }
          },
          onOrder: (req) => {
            const mappedType = req.type === 'SL' ? 'STOP_LOSS' : req.type;
            latestProps.current.onChartOrderRequest?.({
              side: req.side,
              orderType: mappedType,
              price: req.price,
            });
          },
        });
        widgetRef.current = widget;

        // Attach TradeController to render Positions, Working Orders, and Draggable SL/TP Brackets
        const tradeCtrl = new tradeTier.TradeController({
          addPrimitive: (p) => widget.chart.addPrimitive(p, 0),
          removePrimitive: (p) => widget.chart.removePrimitive(p),
        });
        tradeCtrlRef.current = tradeCtrl;

        // Attach live candle-close countdown overlay onto the price axis
        const countdownPrimitive = new BarCountdownPrimitive({
          getInterval: () => widget.interval() || latestProps.current.timeframe,
          getExchange: () => widget.exchange() || latestProps.current.exchange,
          isReplayActive: () => latestProps.current.replayActive,
          getBars: () => widget.series.getData(),
          getNowUtcSec: getExchangeNowUtcSec,
        });
        countdownRef.current = countdownPrimitive;
        widget.chart.addPrimitive(countdownPrimitive, { anchor: 'primary-pane' });

        let lastCountdownSec = Math.floor(getExchangeNowUtcSec());
        const countdownTimer = window.setInterval(() => {
          if (cancelled || document.hidden) return;
          const nowSec = Math.floor(getExchangeNowUtcSec());
          if (nowSec !== lastCountdownSec) {
            lastCountdownSec = nowSec;
            countdownPrimitive.tick();
          }
        }, 250);

        const unsubSymbol = widget.on('symbol', (event) => {
          latestProps.current.onSymbolChange?.(event.symbol);
          countdownPrimitive.tick();
        });
        const unsubInterval = widget.on('interval', (event) => {
          latestProps.current.onTimeframeChange?.(event.interval);
          countdownPrimitive.tick();
        });

        let hoveredBarTime: number | null = null;
        const unsubCrosshair = widget.chart.subscribeCrosshairMove((event) => {
          hoveredBarTime = event.bar?.time ?? event.time;
        });

        const unsubChartClick = widget.chart.on('click', (event) => {
          if (latestProps.current.selectingReplayStart) {
            const selectedTime = hoveredBarTime ?? event.time;
            latestProps.current.onReplayStartSelected?.(utcSecondsToIstTimestamp(selectedTime));
            return;
          }
          const hitId = event.id;
          if (!hitId) return;

          if (hitId.startsWith('order:') && hitId.endsWith('::close')) {
            const orderId = hitId.slice('order:'.length, hitId.length - '::close'.length);
            void latestProps.current.onCancelOrder?.(orderId);
          } else if (hitId.startsWith('position:') && hitId.endsWith('::close')) {
            const matchedPos = tradeCtrl.positionOf(hitId);
            const activePos = latestProps.current.positions.find(
              (p) =>
                p.symbol.toUpperCase() === (matchedPos?.symbol || latestProps.current.symbol).toUpperCase() &&
                (p.product_type || 'CNC').toUpperCase() === (matchedPos?.product || p.product_type || 'CNC').toUpperCase()
            );
            if (activePos?.id) {
              void latestProps.current.onClosePosition?.(activePos.id);
            }
          }
        });

        // Draggable SL / TP / Working Limit Order lines on chart!
        const unsubDragEnd = widget.chart.on('drag:end', (event) => {
          const hitId = event.id;
          const snappedPrice = snapTick(event.price);
          if (!hitId || !Number.isFinite(snappedPrice) || snappedPrice <= 0) return;

          if (hitId.startsWith('order:') && !hitId.endsWith('::close')) {
            const orderId = hitId.slice('order:'.length);
            void latestProps.current.onModifyOrder?.(orderId, snappedPrice);
            return;
          }

          if (hitId.startsWith('bracket-sl:') || hitId.startsWith('bracket-tp:')) {
            const role: 'SL' | 'TP' = hitId.startsWith('bracket-sl:') ? 'SL' : 'TP';
            const matchedPos = tradeCtrl.positionOf(hitId);
            const targetSym = (matchedPos?.symbol || latestProps.current.symbol).toUpperCase();
            const targetProd = (matchedPos?.product || 'CNC').toUpperCase();

            // Check if there is an active pending leg order for this symbol/product/role
            const legOrder = latestProps.current.orders.find(
              (o) =>
                o.status === 'PENDING' &&
                o.symbol?.toUpperCase() === targetSym &&
                (o.product_type || 'CNC').toUpperCase() === targetProd &&
                (o.order_role || '').toUpperCase() === role
            );
            if (legOrder?.id) {
              void latestProps.current.onModifyOrder?.(legOrder.id, snappedPrice);
              return;
            }
            const activePos = latestProps.current.positions.find(
              (p) =>
                p.symbol?.toUpperCase() === targetSym &&
                (p.product_type || 'CNC').toUpperCase() === targetProd
            );
            if (activePos?.id) {
              void latestProps.current.onUpdateBracket?.(activePos.id, role, snappedPrice);
            }
          }
        });

        const unsubData = widget.on('data', (event) => {
          setError(event.error ? String(event.error) : null);
          const loaded = widget.series.getData();
          const lastBar = loaded.length ? loaded[loaded.length - 1] : null;
          if (lastBar && Number.isFinite(lastBar.close)) {
            latestProps.current.onLastBarUpdate?.({
              symbol: latestProps.current.symbol,
              instrumentKey: latestProps.current.instrumentKey,
              close: lastBar.close,
              open: lastBar.open,
              timestamp: lastBar.time,
            });
          }
          countdownPrimitive.tick();
        });

        // Save user's backend chart layout & drawings scoped strictly to current user_id
        const scheduleBackendSave = () => {
          if (!latestProps.current.userId || !widgetRef.current) return;
          if (saveTimer) window.clearTimeout(saveTimer);
          saveTimer = window.setTimeout(() => {
            if (!widgetRef.current || !latestProps.current.userId) return;
            try {
              const state = widgetRef.current.getState();
              const key = latestProps.current.instrumentKey || latestProps.current.symbol;
              const drawingsDoc = widgetRef.current.instrumentDrawings?.document?.({
                symbol: latestProps.current.symbol,
                exchange: latestProps.current.exchange,
              });
              void api.saveChartState({
                instrument_key: key,
                timeframe: latestProps.current.timeframe,
                layout_json: state as any,
                drawings_json: drawingsDoc ?? null,
              }).catch(() => {});
            } catch {
              /* ignore serialization failure during teardown */
            }
          }, 1200);
        };
        const unsubLayout = widget.on('layout', scheduleBackendSave);

        void widget.ready.then(async () => {
          if (cancelled) return;
          if (latestProps.current.userId) {
            try {
              const key = latestProps.current.instrumentKey || latestProps.current.symbol;
              const saved = await api.getChartState(key);
              if (!cancelled && saved?.layout_json && widgetRef.current) {
                widgetRef.current.restoreState(saved.layout_json);
              }
            } catch {
              /* fresh user chart state */
            }
          }
          if (!cancelled) {
            widget.chart.setPriceFormatter(formatChartPrice);
            widget.chart.setPriceScaleOptions({ minPrecision: 2 });
            widget.chart.setAxisChromeOptions({ barCountdown: false, clock: getExchangeNowUtcSec });
            setReady(true);
            countdownPrimitive.tick();
          }
        });

        cleanup = () => {
          window.clearInterval(countdownTimer);
          if (saveTimer) window.clearTimeout(saveTimer);
          unsubSymbol();
          unsubInterval();
          unsubCrosshair();
          unsubChartClick();
          unsubDragEnd();
          unsubData();
          unsubLayout();
          widget.chart.removePrimitive(countdownPrimitive);
          countdownRef.current = null;
          widget.destroy();
          disposeIntervals.forEach((dispose) => dispose());
          disposeIntervals = [];
          tradeCtrlRef.current = null;
        };
      } catch (cause) {
        if (!cancelled) setError(cause instanceof Error ? cause.message : 'Could not initialize the chart.');
      }
    }

    void mount();
    return () => {
      cancelled = true;
      cleanup?.();
      widgetRef.current = null;
    };
  }, [userId]);

  useEffect(() => {
    const widget = widgetRef.current;
    if (!widget) return;
    liveBarRef.current = null;
    setEmptyData(false);
    setError(null);
    if (widget.symbol() !== symbol || widget.exchange() !== exchange) {
      widget.setSymbol(symbol, exchange);
    }
    countdownRef.current?.tick();
  }, [symbol, exchange, exchangeClockOffsetSec]);

  useEffect(() => {
    const widget = widgetRef.current;
    if (!widget || widget.interval() === timeframe) return;
    liveBarRef.current = null;
    try {
      widget.setInterval(timeframe);
      countdownRef.current?.tick();
    } catch {
      /* ignore unsupported intervals */
    }
  }, [timeframe]);

  // Reconcile user's open positions & working/bracket orders onto chart primitives
  useEffect(() => {
    const ctrl = tradeCtrlRef.current;
    const widget = widgetRef.current;
    if (!ctrl || !widget || !ready) return;

    const workingOrders: ChartOrder[] = orders
      .filter((o) => o.status === 'PENDING' && Number(o.limit_price || o.stop_price) > 0)
      .map((o) => {
        const oRole = (o.order_role || 'ENTRY').toUpperCase();
        return {
          id: String(o.id),
          symbol: String(o.symbol).toUpperCase(),
          exchange: String(o.exchange || exchange || 'NSE'),
          product: String(o.product_type || 'CNC'),
          side: o.side,
          type: o.order_type === 'STOP_LOSS' ? 'SL-M' : o.order_type,
          qty: Number(o.quantity),
          filledQty: Number(o.filled_quantity || 0),
          price: Number(o.limit_price || o.stop_price),
          triggerPrice: o.stop_price ? Number(o.stop_price) : undefined,
          status: 'working',
          parentId: o.parent_order_id || undefined,
          role: oRole === 'SL' ? 'sl' : oRole === 'TP' ? 'tp' : 'entry',
        };
      });

    const openPositions: ChartPosition[] = positions
      .filter((p) => Number(p.quantity) !== 0)
      .map((p) => ({
        symbol: String(p.symbol).toUpperCase(),
        exchange: String(p.exchange || exchange || 'NSE'),
        product: String(p.product_type || 'CNC'),
        netQty: Number(p.quantity),
        avgPrice: Number(p.average_buy_price),
      }));

    ctrl.reconcile(workingOrders, openPositions, { symbol: symbol.toUpperCase(), exchange });
  }, [ready, symbol, exchange, orders, positions]);

  // Update chart bars in real time when live Upstox WebSocket ticks arrive!
  useEffect(() => {
    const widget = widgetRef.current;
    const ctrl = tradeCtrlRef.current;
    if (!widget || !ready || replayActive || !liveTick) return;

    const tickSym = (liveTick.symbol || '').toUpperCase();
    const match =
      tickSym === symbol.toUpperCase() ||
      (instrumentKey && liveTick.instrument_key === instrumentKey);
    if (!match || !(liveTick.price > 0)) return;

    ctrl?.onLtp(symbol.toUpperCase(), liveTick.price, exchange);

    const rawSec = liveTick.timestamp
      ? toUtcSeconds(liveTick.timestamp)
      : Math.floor(Date.now() / 1000 + latestProps.current.exchangeClockOffsetSec);
    const barTime = bucketLiveBarTime(rawSec, timeframe, exchange);
    const prevBars = widget.series.getData();
    const lastLoaded = prevBars.length ? prevBars[prevBars.length - 1] : null;
    const cur =
      liveBarRef.current && liveBarRef.current.time === barTime
        ? liveBarRef.current
        : lastLoaded && lastLoaded.time === barTime
        ? { ...lastLoaded }
        : {
            time: barTime,
            open: liveTick.price,
            high: liveTick.price,
            low: liveTick.price,
            close: liveTick.price,
            volume: 0,
          };

    const updatedBar: Bar = {
      time: barTime,
      open: cur.open,
      high: Math.max(cur.high, liveTick.price),
      low: Math.min(cur.low, liveTick.price),
      close: liveTick.price,
      volume: typeof liveTick.volume === 'number' && liveTick.volume > 0 ? cur.volume : cur.volume,
    };
    if (!lastLoaded || barTime >= lastLoaded.time) {
      try {
        widget.series.update(updatedBar);
        liveBarRef.current = updatedBar;
        latestProps.current.onLastBarUpdate?.({
          symbol,
          instrumentKey,
          close: updatedBar.close,
          open: updatedBar.open,
          timestamp: updatedBar.time,
        });
      } catch {
        /* ignore out-of-order live tick during reload */
      }
    }
  }, [ready, replayActive, liveTick, symbol, instrumentKey, exchange, timeframe]);

  // Replay mode initialization & incremental candle streaming
  useEffect(() => {
    const widget = widgetRef.current;
    if (!widget || !ready || !replayActive || wasReplaying.current) return;
    const startAt = latestProps.current.replayStartAt;
    const startTime = startAt ? toUtcSeconds(startAt) : null;
    const loadedBars = widget.series.getData();
    const replayHistory = startTime === null ? [] : loadedBars.filter((bar) => bar.time <= startTime);

    widget.series.setData(replayHistory);
    if (replayHistory.length) {
      const visible = widget.chart.getVisibleLogicalRange();
      const visibleBars = visible ? Math.max(30, Math.ceil(visible.to - visible.from)) : 180;
      widget.chart.setVisibleLogicalRange({
        from: Math.max(0, replayHistory.length - visibleBars),
        to: replayHistory.length - 1,
      });
    }
    lastReplayKey.current = null;
    wasReplaying.current = true;
  }, [ready, replayActive, replayStartAt]);

  useEffect(() => {
    const widget = widgetRef.current;
    const ctrl = tradeCtrlRef.current;
    if (!widget || !ready || !replayActive || !replayBar) return;
    const time = toUtcSeconds(replayBar.timestamp);
    const key = `${time}:${replayBar.close}:${replayBar.volume}`;
    if (lastReplayKey.current === key) return;
    try {
      widget.series.update({
        time,
        open: replayBar.open,
        high: replayBar.high,
        low: replayBar.low,
        close: replayBar.close,
        volume: replayBar.volume,
      });
      ctrl?.onLtp(symbol.toUpperCase(), replayBar.close, exchange);
      lastReplayKey.current = key;
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Replay bar could not be drawn.');
    }
  }, [ready, replayActive, replayBar, symbol, exchange]);

  useEffect(() => {
    const widget = widgetRef.current;
    if (!widget || replayActive || !wasReplaying.current) return;
    wasReplaying.current = false;
    lastReplayKey.current = null;
    void widget.reload();
  }, [replayActive]);

  return (
    <div className="relative h-full min-h-[600px] w-full overflow-hidden rounded-lg border border-[#252d3b] bg-[#0b0e14]">
      <div ref={hostRef} className="h-full w-full" />
      {selectingReplayStart && (
        <div className="pointer-events-none absolute left-1/2 top-14 z-20 -translate-x-1/2 rounded-full border border-blue-400/50 bg-[#11151d]/95 px-3 py-1 text-xs font-medium text-blue-200 shadow-lg">
          Click a candle on the chart to set replay start
        </div>
      )}
      {!ready && !error && (
        <div className="pointer-events-none absolute inset-0 flex items-center justify-center bg-[#0b0e14]/80 text-xs text-gray-400">
          Loading Upstox chart engine...
        </div>
      )}
      {error && (
        <div className="pointer-events-none absolute bottom-12 left-3 right-3 z-20 rounded border border-amber-500/40 bg-[#11151d]/95 px-3 py-2 text-xs text-amber-200">
          {error}
        </div>
      )}
      {!error && emptyData && ready && (
        <div className="pointer-events-none absolute bottom-12 left-3 right-3 z-20 rounded border border-slate-600/50 bg-[#11151d]/95 px-3 py-2 text-xs text-slate-300">
          No historical trades recorded on Upstox for {symbol} ({timeframe}) — contract may be illiquid or awaiting first trade.
        </div>
      )}
    </div>
  );
}
