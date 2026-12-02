import { clearCognitoStorage, refreshCognitoTokenIfNeeded } from '@/lib/cognito';

const API_BASE = process.env.NEXT_PUBLIC_API_URL || 'http://127.0.0.1:8000/api/v1';

export function getAuthToken(): string | null {
  if (typeof window !== 'undefined') {
    return localStorage.getItem('algosphere_token');
  }
  return null;
}

export function setAuthToken(token: string) {
  if (typeof window !== 'undefined') {
    localStorage.setItem('algosphere_token', token);
    if (!localStorage.getItem('algosphere_auth_mode')) {
      localStorage.setItem('algosphere_auth_mode', 'local');
    }
  }
}

export function removeAuthToken() {
  clearCognitoStorage();
}

async function request<T>(endpoint: string, options: RequestInit = {}): Promise<T> {
  let token = await refreshCognitoTokenIfNeeded(false);
  if (!token) token = getAuthToken();

  const makeHeaders = (bearer: string | null) => {
    const h: Record<string, string> = {
      'Content-Type': 'application/json',
      ...(options.headers as Record<string, string>),
    };
    if (bearer) h['Authorization'] = `Bearer ${bearer}`;
    return h;
  };

  let res = await fetch(`${API_BASE}${endpoint}`, {
    ...options,
    headers: makeHeaders(token),
  });

  if (res.status === 401 && typeof window !== 'undefined' && localStorage.getItem('algosphere_auth_mode') === 'cognito') {
    const refreshed = await refreshCognitoTokenIfNeeded(true);
    if (refreshed) {
      res = await fetch(`${API_BASE}${endpoint}`, {
        ...options,
        headers: makeHeaders(refreshed),
      });
    }
  }

  if (!res.ok) {
    let errorDetail = 'API request failed';
    try {
      const err = await res.json();
      errorDetail = err.detail || JSON.stringify(err);
    } catch {
      errorDetail = `HTTP ${res.status}: ${res.statusText}`;
    }
    throw new Error(errorDetail);
  }

  return res.json();
}

export const api = {
  // Auth & User Isolation
  getAuthConfig: () => request<any>('/auth/config'),
  register: (data: any) => request<any>('/auth/register', { method: 'POST', body: JSON.stringify(data) }),
  login: (data: any) => request<any>('/auth/login', { method: 'POST', body: JSON.stringify(data) }),
  getMe: () => request<any>('/auth/me'),
  updatePreferences: (data: any) =>
    request<any>('/auth/preferences', { method: 'PUT', body: JSON.stringify(data) }),
  getChartState: (instrumentKey: string) =>
    request<any>(`/auth/chart-state?instrument_key=${encodeURIComponent(instrumentKey)}`),
  saveChartState: (payload: { instrument_key: string; timeframe?: string; layout_json?: any; drawings_json?: any }) =>
    request<any>('/auth/chart-state', { method: 'PUT', body: JSON.stringify(payload) }),

  // Market & Upstox Data
  getInstruments: (q = '', segment?: string, limit = 50) => {
    let url = `/market/instruments?limit=${limit}&q=${encodeURIComponent(q)}`;
    if (segment) url += `&segment=${encodeURIComponent(segment)}`;
    return request<any[]>(url);
  },
  getQuotes: (symbols?: string) =>
    request<any[]>(`/market/quotes${symbols ? `?symbols=${encodeURIComponent(symbols)}` : ''}`),
  getCandles: (symbol: string, timeframe = '5m', startDate?: string, endDate?: string, limit = 500) => {
    let url = `/market/candles?symbol=${encodeURIComponent(symbol)}&timeframe=${encodeURIComponent(timeframe)}&limit=${limit}`;
    if (startDate) url += `&start_date=${encodeURIComponent(startDate)}`;
    if (endDate) url += `&end_date=${encodeURIComponent(endDate)}`;
    return request<any[]>(url);
  },
  controlReplay: (action: string, symbol?: string, speed?: number, timeframe?: string, startAt?: string) =>
    request<any>('/market/replay/control', {
      method: 'POST',
      body: JSON.stringify({ action, symbol, speed, timeframe, start_at: startAt }),
    }),

  // Upstox Specialized Endpoints
  getUpstoxStatus: () => request<any>('/upstox/status'),
  refreshUpstoxInstruments: () => request<any>('/upstox/instruments/refresh', { method: 'POST' }),
  searchUpstoxInstruments: (q: string, segment?: string, limit = 50) => {
    let url = `/upstox/instruments?q=${encodeURIComponent(q)}&limit=${limit}&use_fallback=true`;
    if (segment) url += `&segment=${encodeURIComponent(segment)}`;
    return request<any[]>(url);
  },
  getUpstoxOptionContracts: (instrumentKey: string, expiryDate?: string) => {
    let url = `/upstox/option-contracts?instrument_key=${encodeURIComponent(instrumentKey)}`;
    if (expiryDate) url += `&expiry_date=${encodeURIComponent(expiryDate)}`;
    return request<any>(url);
  },
  getUpstoxOptionChain: (instrumentKey: string, expiryDate = 'current_week') =>
    request<any>(
      `/upstox/option-chain?instrument_key=${encodeURIComponent(instrumentKey)}&expiry_date=${encodeURIComponent(expiryDate)}`
    ),

  // Watchlists (User-Scoped DB)
  getWatchlists: () => request<any[]>('/watchlists'),
  createWatchlist: (name: string, symbols: string[]) =>
    request<any>('/watchlists', { method: 'POST', body: JSON.stringify({ name, symbols }) }),
  deleteWatchlist: (id: string) => request<any>(`/watchlists/${id}`, { method: 'DELETE' }),
  addToWatchlist: (watchlistId: string, item: { symbol: string; instrument_key?: string; exchange?: string; segment?: string } | string) =>
    request<any>(`/watchlists/${watchlistId}/items`, {
      method: 'POST',
      body: JSON.stringify(typeof item === 'string' ? { symbol: item } : item),
    }),
  removeFromWatchlist: (watchlistId: string, symbol: string) =>
    request<any>(`/watchlists/${watchlistId}/items/${encodeURIComponent(symbol)}`, { method: 'DELETE' }),

  // Strategies
  getStrategies: () => request<any[]>('/strategies'),
  createStrategy: (strategy: any) =>
    request<any>('/strategies', { method: 'POST', body: JSON.stringify(strategy) }),
  deleteStrategy: (id: string) => request<any>(`/strategies/${id}`, { method: 'DELETE' }),

  // Backtesting
  runBacktest: (backtestReq: any) =>
    request<any>('/backtests/run', { method: 'POST', body: JSON.stringify(backtestReq) }),
  getBacktests: () => request<any[]>('/backtests'),
  getBacktestResult: (jobId: string) => request<any>(`/backtests/${jobId}`),

  // Orders & Paper Trading
  previewOrderCharges: (payload: any) =>
    request<any>('/orders/preview-charges', { method: 'POST', body: JSON.stringify(payload) }),
  placeOrder: (order: any) => request<any>('/orders', { method: 'POST', body: JSON.stringify(order) }),
  placeReplayOrder: (sessionId: string, order: any) =>
    request<any>('/orders/replay', {
      method: 'POST',
      body: JSON.stringify({ session_id: sessionId, order }),
    }),
  modifyOrder: (orderId: string, patch: { limit_price?: number; stop_price?: number; quantity?: number }) =>
    request<any>(`/orders/${encodeURIComponent(orderId)}`, { method: 'PATCH', body: JSON.stringify(patch) }),
  cancelOrder: (orderId: string) =>
    request<any>(`/orders/${encodeURIComponent(orderId)}`, { method: 'DELETE' }),
  updatePositionBracket: (
    positionId: string,
    payload: {
      stop_loss_price?: number;
      stop_loss_limit_price?: number;
      stop_loss_execution?: 'MARKET' | 'LIMIT';
      target_price?: number;
      target_execution?: 'LIMIT' | 'MARKET';
      clear_stop_loss?: boolean;
      clear_target?: boolean;
    }
  ) =>
    request<any[]>(`/orders/positions/${encodeURIComponent(positionId)}/bracket`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  closePosition: (positionId: string) =>
    request<any>(`/orders/positions/${encodeURIComponent(positionId)}/close`, { method: 'POST' }),
  getOrders: () => request<any[]>('/orders'),
  getTrades: () => request<any[]>('/trades'),
  getTradeSummary: () => request<any>('/trades/summary'),

  // Portfolio & Variable Virtual Cash
  getPortfolio: () => request<any>('/portfolio'),
  adjustFunds: (action: 'DEPOSIT' | 'WITHDRAW', amount: number, note = '') =>
    request<any>('/portfolio/funds', {
      method: 'POST',
      body: JSON.stringify({ action, amount, note }),
    }),
  getFundHistory: () => request<any[]>('/portfolio/funds/history'),
  resetPortfolio: () => request<any>('/portfolio/reset', { method: 'POST' }),

  // Analytics
  getAnalytics: () => request<any>('/analytics/summary'),
};
