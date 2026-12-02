export const IST_OFFSET_SECONDS = 19800;

const FIXED_INTERVAL_SECONDS: Record<string, number> = {
  '1m': 60,
  '2m': 120,
  '3m': 180,
  '5m': 300,
  '10m': 600,
  '15m': 900,
  '30m': 1800,
  '45m': 2700,
  '1h': 3600,
  '2h': 7200,
  '4h': 14400,
  '1d': 86400,
  '1w': 604800,
  '1mo': 2592000,
};

export function approximateIntervalSeconds(interval: string): number {
  const tf = interval.trim().toLowerCase();
  if (FIXED_INTERVAL_SECONDS[tf]) return FIXED_INTERVAL_SECONDS[tf];
  const match = tf.match(/^(\d+)(m|h|d|w|mo)$/);
  if (!match) return 300;
  const qty = Number(match[1]);
  const unit = match[2];
  const mult = unit === 'm' ? 60 : unit === 'h' ? 3600 : unit === 'd' ? 86400 : unit === 'w' ? 604800 : 2592000;
  return qty * mult;
}

/**
 * Determine whether US Daylight Saving Time is active for a given UTC/IST year-month-day
 * (MCX shifts session close between 23:30 IST during US DST and 23:55 IST in winter).
 */
function isUsDstActive(utcYear: number, utcMonth0: number, utcDay: number): boolean {
  // M+1 indexing: Jan(0)..Feb(1) off, Dec(11) off, Apr(3)..Oct(9) on
  if (utcMonth0 < 2 || utcMonth0 > 10) return false;
  if (utcMonth0 > 2 && utcMonth0 < 10) return true;
  if (utcMonth0 === 2) {
    // 2nd Sunday of March
    const mar1Dow = new Date(Date.UTC(utcYear, 2, 1)).getUTCDay();
    const secondSun = 1 + ((7 - mar1Dow) % 7) + 7;
    return utcDay >= secondSun;
  }
  // November (1st Sunday of November)
  const nov1Dow = new Date(Date.UTC(utcYear, 10, 1)).getUTCDay();
  const firstSun = 1 + ((7 - nov1Dow) % 7);
  return utcDay < firstSun;
}

export function getExchangeSessionBounds(
  istSec: number,
  exchange = 'NSE',
  lastBarTimeUtcSec?: number
): { openSecOfDay: number; closeSecOfDay: number; isMcx: boolean } {
  const isMcx = exchange.toUpperCase().includes('MCX');
  if (!isMcx) {
    return {
      openSecOfDay: 9 * 3600 + 15 * 60, // 09:15:00 IST
      closeSecOfDay: 15 * 3600 + 30 * 60, // 15:30:00 IST
      isMcx: false,
    };
  }

  const d = new Date(istSec * 1000);
  const dstOn = isUsDstActive(d.getUTCFullYear(), d.getUTCMonth(), d.getUTCDate());
  let closeSecOfDay = dstOn ? 23 * 3600 + 30 * 60 : 23 * 3600 + 55 * 60;

  // Override to 23:55 dynamically if a live bar already prints >= 23:30 IST today
  if (lastBarTimeUtcSec !== undefined) {
    const barIstSec = lastBarTimeUtcSec + IST_OFFSET_SECONDS;
    const todayMid = Math.floor(istSec / 86400) * 86400;
    const barMid = Math.floor(barIstSec / 86400) * 86400;
    if (barMid === todayMid && barIstSec - barMid >= 23 * 3600 + 30 * 60) {
      closeSecOfDay = 23 * 3600 + 55 * 60;
    }
  }

  return {
    openSecOfDay: 9 * 3600, // 09:00:00 IST
    closeSecOfDay,
    isMcx: true,
  };
}

/**
 * Maps a live tick UTC second to the exact Upstox bar opening UTC second for any timeframe.
 */
export function bucketLiveBarTime(utcSec: number, interval: string, exchange = 'NSE'): number {
  const tf = interval.trim().toLowerCase();
  const istSec = utcSec + IST_OFFSET_SECONDS;
  const dayMidnightIst = Math.floor(istSec / 86400) * 86400;

  if (tf === '1d') {
    return dayMidnightIst - IST_OFFSET_SECONDS;
  }
  if (tf === '1w') {
    const d = new Date(dayMidnightIst * 1000);
    const daysSinceMonday = (d.getUTCDay() + 6) % 7;
    return dayMidnightIst - daysSinceMonday * 86400 - IST_OFFSET_SECONDS;
  }
  if (tf === '1mo') {
    const d = new Date(dayMidnightIst * 1000);
    const monthStartIst = Math.floor(Date.UTC(d.getUTCFullYear(), d.getUTCMonth(), 1) / 1000);
    return monthStartIst - IST_OFFSET_SECONDS;
  }

  const step = approximateIntervalSeconds(tf);
  if (step >= 86400) {
    return dayMidnightIst - IST_OFFSET_SECONDS;
  }

  const { openSecOfDay } = getExchangeSessionBounds(istSec, exchange);
  const sessionOpenIst = dayMidnightIst + openSecOfDay;
  if (istSec >= sessionOpenIst) {
    const bucketIdx = Math.floor((istSec - sessionOpenIst) / step);
    return sessionOpenIst + bucketIdx * step - IST_OFFSET_SECONDS;
  }
  return Math.floor(utcSec / step) * step;
}

export interface CandleCountdownState {
  visible: boolean;
  isLive: boolean;
  isClosed: boolean;
  label: string;
  remainingSec: number | null;
  targetCloseUtcSec: number | null;
}

function pad2(n: number): string {
  return n < 10 ? `0${n}` : String(n);
}

export function formatCandleCountdown(remainingSec: number): string {
  const sec = Math.max(0, Math.ceil(remainingSec));
  if (sec >= 86400) {
    const days = Math.floor(sec / 86400);
    const hours = Math.floor((sec % 86400) / 3600);
    return `${days}d ${pad2(hours)}h`;
  }
  const hours = Math.floor(sec / 3600);
  const mins = Math.floor((sec % 3600) / 60);
  const secs = sec % 60;
  if (hours > 0) {
    return `${pad2(hours)}:${pad2(mins)}:${pad2(secs)}`;
  }
  return `${pad2(mins)}:${pad2(secs)}`;
}

/**
 * Computes exact live candle-close remaining time across all timeframes (1m..1mo)
 * respecting NSE/BSE (09:15-15:30 IST) and MCX (09:00-23:30/23:55 IST) sessions.
 */
export function computeCandleCloseCountdown(params: {
  nowUtcSec: number;
  interval: string;
  exchange?: string;
  lastBarTime?: number;
  replayActive?: boolean;
}): CandleCountdownState {
  const { nowUtcSec, interval, exchange = 'NSE', lastBarTime, replayActive = false } = params;
  if (replayActive || !Number.isFinite(nowUtcSec)) {
    return {
      visible: false,
      isLive: false,
      isClosed: false,
      label: '',
      remainingSec: null,
      targetCloseUtcSec: null,
    };
  }

  const tf = interval.trim().toLowerCase();
  const istSec = nowUtcSec + IST_OFFSET_SECONDS;
  const dayMidnightIst = Math.floor(istSec / 86400) * 86400;
  const secOfDay = istSec - dayMidnightIst;
  const d = new Date(dayMidnightIst * 1000);
  const dow = d.getUTCDay(); // 0 = Sun, 1 = Mon, ..., 5 = Fri, 6 = Sat
  const isWeekday = dow >= 1 && dow <= 5;
  const { openSecOfDay, closeSecOfDay } = getExchangeSessionBounds(istSec, exchange, lastBarTime);

  // Weekly timeframe: open Mon..Fri until Friday's session close
  if (tf === '1w') {
    const fridayOffset = dow === 0 ? -2 : 5 - dow;
    const fridayMidnightIst = dayMidnightIst + fridayOffset * 86400;
    const fridayBounds = getExchangeSessionBounds(fridayMidnightIst, exchange, lastBarTime);
    const targetCloseUtcSec = fridayMidnightIst + fridayBounds.closeSecOfDay - IST_OFFSET_SECONDS;
    if (!isWeekday || nowUtcSec >= targetCloseUtcSec) {
      return {
        visible: true,
        isLive: false,
        isClosed: true,
        label: 'Closed',
        remainingSec: 0,
        targetCloseUtcSec: null,
      };
    }
    const remainingSec = Math.max(0, targetCloseUtcSec - nowUtcSec);
    return {
      visible: true,
      isLive: true,
      isClosed: false,
      label: formatCandleCountdown(remainingSec),
      remainingSec,
      targetCloseUtcSec,
    };
  }

  // Monthly timeframe: open until last weekday of the IST month at session close
  if (tf === '1mo') {
    const lastDayObj = new Date(Date.UTC(d.getUTCFullYear(), d.getUTCMonth() + 1, 0));
    const lastDow = lastDayObj.getUTCDay();
    const backDays = lastDow === 0 ? 2 : lastDow === 6 ? 1 : 0;
    const lastTradingMidIst = Math.floor(lastDayObj.getTime() / 1000) - backDays * 86400;
    const monthEndBounds = getExchangeSessionBounds(lastTradingMidIst, exchange, lastBarTime);
    const targetCloseUtcSec = lastTradingMidIst + monthEndBounds.closeSecOfDay - IST_OFFSET_SECONDS;
    if (nowUtcSec >= targetCloseUtcSec) {
      return {
        visible: true,
        isLive: false,
        isClosed: true,
        label: 'Closed',
        remainingSec: 0,
        targetCloseUtcSec: null,
      };
    }
    const remainingSec = Math.max(0, targetCloseUtcSec - nowUtcSec);
    return {
      visible: true,
      isLive: true,
      isClosed: false,
      label: formatCandleCountdown(remainingSec),
      remainingSec,
      targetCloseUtcSec,
    };
  }

  const stepSec = approximateIntervalSeconds(tf);
  const inRegularSession = isWeekday && secOfDay >= openSecOfDay && secOfDay < closeSecOfDay;
  const activeLiveBarToday =
    lastBarTime !== undefined &&
    Number.isFinite(lastBarTime) &&
    lastBarTime >= dayMidnightIst - IST_OFFSET_SECONDS &&
    nowUtcSec >= lastBarTime &&
    nowUtcSec - lastBarTime < stepSec;

  if (!inRegularSession && !activeLiveBarToday) {
    return {
      visible: true,
      isLive: false,
      isClosed: true,
      label: 'Closed',
      remainingSec: 0,
      targetCloseUtcSec: null,
    };
  }

  const sessionCloseUtcSec = dayMidnightIst + closeSecOfDay - IST_OFFSET_SECONDS;

  if (tf === '1d') {
    const targetCloseUtcSec = activeLiveBarToday && !inRegularSession ? lastBarTime! + 86400 : sessionCloseUtcSec;
    const remainingSec = Math.max(0, targetCloseUtcSec - nowUtcSec);
    return {
      visible: true,
      isLive: true,
      isClosed: false,
      label: formatCandleCountdown(remainingSec),
      remainingSec,
      targetCloseUtcSec,
    };
  }

  // Intraday timeframes (1m..4h): compute bar close from exchange session open, capped at session close
  let targetCloseUtcSec: number;
  if (inRegularSession) {
    const elapsedSinceOpen = Math.max(0, secOfDay - openSecOfDay);
    const barIdx = Math.floor(elapsedSinceOpen / stepSec);
    const barEndSecOfDay = Math.min(closeSecOfDay, openSecOfDay + (barIdx + 1) * stepSec);
    targetCloseUtcSec = dayMidnightIst + barEndSecOfDay - IST_OFFSET_SECONDS;
  } else {
    // Special trading session outside standard hours (e.g. Muhurat trading)
    targetCloseUtcSec = lastBarTime! + stepSec;
  }

  const remainingSec = Math.max(0, targetCloseUtcSec - nowUtcSec);
  return {
    visible: true,
    isLive: true,
    isClosed: false,
    label: formatCandleCountdown(remainingSec),
    remainingSec,
    targetCloseUtcSec,
  };
}
