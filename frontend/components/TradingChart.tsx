'use client';

import React, { useEffect, useRef } from 'react';
import { createChart, ColorType, IChartApi, ISeriesApi } from 'lightweight-charts';

interface Candle {
  timestamp: string;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
}

interface TradingChartProps {
  candles: Candle[];
  symbol: string;
  timeframe: string;
}

export default function TradingChart({ candles, symbol, timeframe }: TradingChartProps) {
  const chartContainerRef = useRef<HTMLDivElement>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const candleSeriesRef = useRef<ISeriesApi<'Candlestick'> | null>(null);
  const volumeSeriesRef = useRef<ISeriesApi<'Histogram'> | null>(null);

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
      const timeSec = Math.floor(new Date(c.timestamp.replace(' ', 'T')).getTime() / 1000);
      return {
        time: (isNaN(timeSec) ? c.timestamp.split(' ')[0] : timeSec) as any,
        open: c.open,
        high: c.high,
        low: c.low,
        close: c.close,
      };
    });

    const formattedVolume = candles.map((c) => {
      const timeSec = Math.floor(new Date(c.timestamp.replace(' ', 'T')).getTime() / 1000);
      return {
        time: (isNaN(timeSec) ? c.timestamp.split(' ')[0] : timeSec) as any,
        value: c.volume,
        color: c.close >= c.open ? 'rgba(16, 185, 129, 0.4)' : 'rgba(239, 68, 68, 0.4)',
      };
    });

    try {
      candleSeriesRef.current.setData(formattedCandles);
      volumeSeriesRef.current.setData(formattedVolume);
      chartRef.current?.timeScale().fitContent();
    } catch (e) {
      console.warn('Error rendering candles in chart', e);
    }
  }, [candles]);

  return (
    <div className="relative w-full h-full min-h-[380px] md:min-h-[460px] flex flex-col bg-[#0B0E14] rounded-lg border border-[#2A3040] overflow-hidden">
      <div className="flex items-center justify-between px-3 py-2 border-b border-[#2A3040] bg-[#151922] text-xs">
        <div className="flex items-center space-x-2">
          <span className="font-semibold text-white tracking-wide">{symbol}</span>
          <span className="px-1.5 py-0.5 rounded bg-[#2A3040] text-gray-300 uppercase font-mono">{timeframe}</span>
          <span className="text-gray-400">HISTORICAL PARQUET DATA</span>
        </div>
        {candles.length > 0 && (
          <div className="hidden sm:flex items-center space-x-4 font-mono text-gray-300">
            <span>O: <span className="text-white">{candles[candles.length - 1].open}</span></span>
            <span>H: <span className="text-emerald-400">{candles[candles.length - 1].high}</span></span>
            <span>L: <span className="text-rose-400">{candles[candles.length - 1].low}</span></span>
            <span>C: <span className="text-white">{candles[candles.length - 1].close}</span></span>
          </div>
        )}
      </div>
      <div ref={chartContainerRef} className="w-full flex-1" />
    </div>
  );
}
