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
  }
}

export function removeAuthToken() {
  if (typeof window !== 'undefined') {
    localStorage.removeItem('algosphere_token');
  }
}

async function request<T>(endpoint: string, options: RequestInit = {}): Promise<T> {
  const token = getAuthToken();
  const headers: Record<string, string> = {
    'Content-Type': 'application/json',
    ...(options.headers as Record<string, string>),
  };

  if (token) {
    headers['Authorization'] = `Bearer ${token}`;
  }

  const res = await fetch(`${API_BASE}${endpoint}`, {
    ...options,
    headers,
  });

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
  // Auth
  register: (data: any) => request<any>('/auth/register', { method: 'POST', body: JSON.stringify(data) }),
  login: (data: any) => request<any>('/auth/login', { method: 'POST', body: JSON.stringify(data) }),
  getMe: () => request<any>('/auth/me'),

  // Market
  getInstruments: () => request<any[]>('/market/instruments'),
  getQuotes: (symbols?: string) => request<any[]>(`/market/quotes${symbols ? `?symbols=${symbols}` : ''}`),
  getCandles: (symbol: string, timeframe = '5m', startDate?: string, endDate?: string, limit = 500) => {
    let url = `/market/candles?symbol=${symbol}&timeframe=${timeframe}&limit=${limit}`;
    if (startDate) url += `&start_date=${startDate}`;
    if (endDate) url += `&end_date=${endDate}`;
    return request<any[]>(url);
  },
  controlReplay: (action: string, symbol?: string, speed?: number, timeframe?: string) =>
    request<any>('/market/replay/control', {
      method: 'POST',
      body: JSON.stringify({ action, symbol, speed, timeframe }),
    }),

  // Watchlists
  getWatchlists: () => request<any[]>('/watchlists'),
  createWatchlist: (name: string, symbols: string[]) =>
    request<any>('/watchlists', { method: 'POST', body: JSON.stringify({ name, symbols }) }),
  deleteWatchlist: (id: string) => request<any>(`/watchlists/${id}`, { method: 'DELETE' }),
  addToWatchlist: (watchlistId: string, symbol: string) =>
    request<any>(`/watchlists/${watchlistId}/items`, { method: 'POST', body: JSON.stringify({ symbol }) }),
  removeFromWatchlist: (watchlistId: string, symbol: string) =>
    request<any>(`/watchlists/${watchlistId}/items/${symbol}`, { method: 'DELETE' }),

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
  placeOrder: (order: any) => request<any>('/orders', { method: 'POST', body: JSON.stringify(order) }),
  getOrders: () => request<any[]>('/orders'),
  getTrades: () => request<any[]>('/trades'),

  // Portfolio
  getPortfolio: () => request<any>('/portfolio'),
  resetPortfolio: () => request<any>('/portfolio/reset', { method: 'POST' }),

  // Analytics
  getAnalytics: () => request<any>('/analytics/summary'),
};
