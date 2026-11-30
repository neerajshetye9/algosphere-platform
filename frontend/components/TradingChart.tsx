'use client';

import React, { useEffect, useRef } from 'react';
import { createChart, ColorType, IChartApi, ISeriesApi, TickMarkType, Time } from 'lightweight-charts';

interface Candle {
  timestamp: string;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
  is_derived?: boolean;
}

interface TradingChartProps {
  candles: Candle[];
  symbol: string;
  timeframe: string;
  overlays?: string[];
}

const OVERLAY_COLORS: Record<string, string> = { 'EMA 9': '#f59e0b', 'EMA 21': '#a78bfa', 'SMA 20': '#38bdf8', 'VWAP': '#f472b6' };

function toChartTimestamp(value: string): number {
  const normalized = value.trim().replace(' ', 'T');
  const hasOffset = /(?:Z|[+-]\d{2}:?\d{2})$/i.test(normalized);
  if (hasOffset) return Math.floor(Date.parse(normalized) / 1000);
  const match = normalized.match(/^(\d{4})-(\d{2})-(\d{2})(?:T(\d{2}):(\d{2})(?::(\d{2}))?)?/);
  if (!match) return Math.floor(Date.parse(normalized) / 1000);
  const [, year, month, day, hour = '0', minute = '0', second = '0'] = match;
  // Dataset timestamps without offsets are exchange wall time (Asia/Kolkata).
  return Math.floor((Date.UTC(+year, +month - 1, +day, +hour, +minute, +second) - (5.5 * 60 * 60 * 1000)) / 1000);
}

function formatIstTick(time: Time, tickType: TickMarkType): string | null {
  if (typeof time !== 'number') return null;
  const date = new Date(time * 1000);
  const opts: Intl.DateTimeFormatOptions = tickType === TickMarkType.Year
    ? { year: 'numeric' }
    : tickType === TickMarkType.Month
      ? { month: 'short', year: '2-digit' }
      : tickType === TickMarkType.DayOfMonth
        ? { day: '2-digit', month: 'short' }
        : { hour: '2-digit', minute: '2-digit', hour12: false, timeZone: 'Asia/Kolkata' };
  return new Intl.DateTimeFormat('en-IN', { ...opts, timeZone: 'Asia/Kolkata' }).format(date);
}

export default function TradingChart({ candles, symbol, timeframe, overlays = [] }: TradingChartProps) {
  const chartContainerRef = useRef<HTMLDivElement>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const candleSeriesRef = useRef<ISeriesApi<'Candlestick'> | null>(null);
  const volumeSeriesRef = useRef<ISeriesApi<'Histogram'> | null>(null);
  const overlaySeriesRef = useRef<Map<string, ISeriesApi<'Line'>>>(new Map());

  useEffect(() => {
    if (!chartContainerRef.current) return;

    // Initialize Lightweight Chart
    const chart = createChart(chartContainerRef.current, {
      layout: {
        background: { type: ColorType.Solid, color: '#0B0E14' },
        textColor: '#94A3B8',
      },
      grid: {
        vertLines: { color: '#1E2430' },
        horzLines: { color: '#1E2430' },
      },
      crosshair: {
        mode: 1,
      },
      rightPriceScale: {
        borderColor: '#2A3040',
        scaleMargins: {
          top: 0.1,
          bottom: 0.25,
        },
      },
      timeScale: {
        borderColor: '#2A3040',
        timeVisible: true,
        secondsVisible: false,
        tickMarkFormatter: formatIstTick,
      },
    });

    const candleSeries = chart.addCandlestickSeries({
      upColor: '#10B981',
      downColor: '#EF4444',
      borderVisible: false,
      wickUpColor: '#10B981',
      wickDownColor: '#EF4444',
    });

    const volumeSeries = chart.addHistogramSeries({
      color: '#2563EB',
      priceFormat: {
        type: 'volume',
      },
      priceScaleId: '',
    });

    chart.priceScale('').applyOptions({
      scaleMargins: {
        top: 0.8,
        bottom: 0,
      },
    });

    chartRef.current = chart;
    candleSeriesRef.current = candleSeries;
    volumeSeriesRef.current = volumeSeries;

    const handleResize = () => {
      if (chartContainerRef.current) {
        chart.applyOptions({
          width: chartContainerRef.current.clientWidth,
          height: chartContainerRef.current.clientHeight || 450,
        });
      }
    };

    window.addEventListener('resize', handleResize);
    handleResize();

    return () => {
      window.removeEventListener('resize', handleResize);
      chart.remove();
    };
  }, []);

  useEffect(() => {
    if (!candleSeriesRef.current || !volumeSeriesRef.current || !candles.length) return;

    // Format candle timestamps for Lightweight Charts (supports UNIX timestamps or YYYY-MM-DD)
    const formattedCandles = candles.map((c) => {
      // Parse timestamp string to seconds
      const timeSec = toChartTimestamp(c.timestamp);
      return {
        time: (isNaN(timeSec) ? c.timestamp.split(' ')[0] : timeSec) as any,
        open: c.open,
        high: c.high,
        low: c.low,
        close: c.close,
      };
    });

    const formattedVolume = candles.map((c) => {
      const timeSec = toChartTimestamp(c.timestamp);
      return {
        time: (isNaN(timeSec) ? c.timestamp.split(' ')[0] : timeSec) as any,
        value: c.volume,
        color: c.close >= c.open ? 'rgba(16, 185, 129, 0.4)' : 'rgba(239, 68, 68, 0.4)',
      };
    });

    try {
      candleSeriesRef.current.setData(formattedCandles);
      volumeSeriesRef.current.setData(formattedVolume);
      volumeSeriesRef.current.applyOptions({ visible: candles.some((c) => c.volume > 0) });
      chartRef.current?.timeScale().fitContent();
    } catch (e) {
      console.warn('Error rendering candles in chart', e);
    }
  }, [candles]);

  useEffect(() => {
    const chart = chartRef.current;
    if (!chart || candles.length === 0) return;
    const times = candles.map((c) => toChartTimestamp(c.timestamp));
    const close = candles.map((c) => c.close);
    const wanted = new Set(overlays);
    overlaySeriesRef.current.forEach((series, key) => {
      if (!wanted.has(key)) { chart.removeSeries(series); overlaySeriesRef.current.delete(key); }
    });
    for (const key of overlays) {
      const period = Number(key.split(' ')[1]) || 1;
      const color = OVERLAY_COLORS[key] || '#94a3b8';
      let series = overlaySeriesRef.current.get(key);
      if (!series) {
        series = chart.addLineSeries({ color, lineWidth: 2, priceLineVisible: false, lastValueVisible: true, title: key });
        overlaySeriesRef.current.set(key, series);
      }
      let ema = 0;
      const alpha = 2 / (period + 1);
      let rolling = 0;
      let pv = 0;
      let volume = 0;
      const points = close.map((value, i) => {
        rolling += value;
        if (i >= period) rolling -= close[i - period];
        ema = i === 0 ? value : value * alpha + ema * (1 - alpha);
        if (key === 'VWAP') {
          if (i === 0 || candles[i].timestamp.slice(0, 10) !== candles[i - 1].timestamp.slice(0, 10)) { pv = 0; volume = 0; }
          const typical = (candles[i].high + candles[i].low + value) / 3;
          pv += typical * candles[i].volume;
          volume += candles[i].volume;
        }
        const v = key === 'VWAP' ? (volume ? pv / volume : value) : key.startsWith('EMA') ? (i >= period - 1 ? ema : null) : (i >= period - 1 ? rolling / period : null);
        return v === null ? null : { time: times[i] as any, value: v };
      }).filter(Boolean) as any[];
      series.setData(points);
    }
  }, [candles, overlays]);

  return (
    <div className="relative w-full h-full min-h-[380px] md:min-h-[460px] flex flex-col bg-[#0B0E14] rounded-lg border border-[#2A3040] overflow-hidden">
      <div className="flex items-center justify-between px-3 py-2 border-b border-[#2A3040] bg-[#151922] text-xs">
        <div className="flex items-center space-x-2">
          <span className="font-semibold text-white tracking-wide">{symbol}</span>
          <span className="px-1.5 py-0.5 rounded bg-[#2A3040] text-gray-300 uppercase font-mono">{timeframe}</span>
          <span className="text-gray-400">{candles.some((c) => c.is_derived) ? 'NIFTY SPOT · DERIVED OHLC' : 'HISTORICAL OHLC'} · {candles.length.toLocaleString('en-IN')} BARS · IST</span>
        </div>
        {candles.length > 0 && (
          <div className="hidden sm:flex items-center space-x-4 font-mono text-gray-300">
            <span>O: <span className="text-white">{candles[candles.length - 1].open}</span></span>
            <span>H: <span className="text-emerald-400">{candles[candles.length - 1].high}</span></span>
            <span>L: <span className="text-rose-400">{candles[candles.length - 1].low}</span></span>
            <span>C: <span className="text-white">{candles[candles.length - 1].close}</span></span>
            <span>{new Intl.DateTimeFormat('en-IN', { timeZone: 'Asia/Kolkata', dateStyle: 'medium', timeStyle: 'short' }).format(new Date(toChartTimestamp(candles[candles.length - 1].timestamp) * 1000))} IST</span>
          </div>
        )}
      </div>
      <div ref={chartContainerRef} className="w-full flex-1" />
    </div>
  );
}
