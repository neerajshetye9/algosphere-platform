import type { Bar, IPrimitive, PrimitiveHost, PrimitiveRenderContext, ZOrder } from 'openalgo-charts';
import { computeCandleCloseCountdown } from './candleCountdown';

export interface BarCountdownSource {
  getInterval: () => string;
  getExchange: () => string;
  isReplayActive: () => boolean;
  getBars: () => readonly Bar[];
  getNowUtcSec?: () => number;
}

/**
 * Renders the live candle-close countdown directly inside the price-axis last-price pill,
 * keeping exact second-level sync across all timeframes (1m..1mo) and NSE/BSE/MCX sessions.
 */
export class BarCountdownPrimitive implements IPrimitive {
  private host: PrimitiveHost | null = null;
  private readonly source: BarCountdownSource;

  constructor(source: BarCountdownSource) {
    this.source = source;
  }

  zOrder(): ZOrder {
    return 'top';
  }

  attached(host: PrimitiveHost): void {
    this.host = host;
  }

  detached(): void {
    this.host = null;
  }

  tick(): void {
    this.host?.requestUpdate();
  }

  draw(ctx: CanvasRenderingContext2D, rc: PrimitiveRenderContext): void {
    if (rc.priceAxisSide === 'hidden' || !(rc.priceAxisWidth > 0)) return;

    const bars = rc.bars?.() ?? this.source.getBars();
    if (!bars || bars.length === 0) return;

    const lastBar = bars[bars.length - 1];
    if (!lastBar || !Number.isFinite(lastBar.close)) return;

    const dpr = rc.dpr || 1;
    const rawY = rc.priceScale.priceToY(lastBar.close);
    if (!Number.isFinite(rawY)) return;

    const plotH = Math.round(rc.plotHeight * dpr);
    const yCenter = Math.round(rawY * dpr);
    if (yCenter < 0 || yCenter > plotH) return;

    const nowUtcSec = this.source.getNowUtcSec ? this.source.getNowUtcSec() : Date.now() / 1000;
    const state = computeCandleCloseCountdown({
      nowUtcSec,
      interval: this.source.getInterval(),
      exchange: this.source.getExchange(),
      lastBarTime: lastBar.time,
      replayActive: this.source.isReplayActive(),
    });
    if (!state.visible || !state.label) return;

    const isUp = lastBar.close >= (Number.isFinite(lastBar.open) ? lastBar.open : lastBar.close);
    const pillBg = isUp ? '#26a69a' : '#ef5350';
    const textPrimary = '#0d0e12';
    const ltpText = rc.priceScale.format(lastBar.close);

    const priceFontPx = Math.round(11 * dpr);
    const timerFontPx = Math.round(10 * dpr);
    const priceFont = `600 ${priceFontPx}px system-ui, -apple-system, sans-serif`;
    const timerFont = `600 ${timerFontPx}px ui-monospace, SFMono-Regular, Menlo, monospace`;

    ctx.save();
    ctx.font = priceFont;
    const ltpWidth = ctx.measureText(ltpText).width;
    ctx.font = timerFont;
    const timerWidth = ctx.measureText(state.label).width;

    const padX = Math.round(6 * dpr);
    const axisW = Math.round(rc.priceAxisWidth * dpr) - 1;
    const tagW = Math.min(axisW, Math.max(ltpWidth, timerWidth) + 2 * padX);
    const tagH = Math.round(29 * dpr);

    // Clamp vertically inside chart area so low-near-bottom tags do not get cut off
    const clampedTop = Math.max(0, Math.min(plotH - tagH, yCenter - Math.round(8 * dpr)));
    const splitY = clampedTop + Math.round(15.5 * dpr);

    let tagX: number;
    if (rc.priceAxisSide === 'left') {
      const innerEdge = rc.priceAxisOffset !== undefined ? Math.round(rc.priceAxisOffset * dpr) : 0;
      tagX = innerEdge - tagW - 1;
    } else {
      const innerEdge =
        rc.priceAxisOffset !== undefined ? Math.round(rc.priceAxisOffset * dpr) : Math.round(rc.plotWidth * dpr);
      tagX = innerEdge + 1;
    }

    // Unified two-row badge: top row LTP, bottom row real-time candle countdown
    ctx.fillStyle = pillBg;
    ctx.fillRect(tagX, clampedTop, tagW, tagH);

    // Subtle divider between LTP and countdown when Closed or dim state
    if (state.isClosed) {
      ctx.fillStyle = 'rgba(13, 14, 18, 0.22)';
      ctx.fillRect(tagX, splitY, tagW, tagH - (splitY - clampedTop));
    }

    ctx.textAlign = 'left';
    ctx.textBaseline = 'middle';
    ctx.fillStyle = textPrimary;
    ctx.font = priceFont;
    ctx.fillText(ltpText, tagX + padX, clampedTop + Math.round(8 * dpr));

    ctx.font = timerFont;
    ctx.fillStyle = state.isClosed ? '#0d0e12' : 'rgba(13, 14, 18, 0.92)';
    ctx.fillText(state.label, tagX + padX, clampedTop + Math.round(22 * dpr));

    ctx.restore();
  }
}
