import { getAuthToken } from '@/lib/api';
import { refreshCognitoTokenIfNeeded } from '@/lib/cognito';

type MessageHandler = (data: any) => void;

class MarketWebSocket {
  private ws: WebSocket | null = null;
  private url: string;
  private handlers: Set<MessageHandler> = new Set();
  private reconnectInterval = 3000;
  private isConnecting = false;
  private token: string | null = null;
  private replaySessions = new Set<string>();
  private marketSymbols = new Set<string>();

  constructor() {
    this.url = process.env.NEXT_PUBLIC_WS_URL || 'ws://127.0.0.1:8000/ws/market';
  }

  public connect(token?: string | null) {
    if (typeof window === 'undefined' || this.ws || this.isConnecting) return;
    if (token !== undefined) this.token = token;
    this.isConnecting = true;

    void (async () => {
      try {
        const fresh = await refreshCognitoTokenIfNeeded(false);
        const activeToken = fresh || this.token || getAuthToken();
        if (activeToken) this.token = activeToken;

        const resolvedBase = this.url.startsWith('/')
          ? `${window.location.protocol === 'https:' ? 'wss:' : 'ws:'}//${window.location.host}${this.url}`
          : this.url;
        const url = new URL(resolvedBase);
        if (activeToken) url.searchParams.set('token', activeToken);
        this.ws = new WebSocket(url.toString());

        this.ws.onopen = () => {
          this.isConnecting = false;
          console.log('[AlgoSphere WS] Connected to market stream');
          if (this.marketSymbols.size) this.sendMarketSubscription();
          this.replaySessions.forEach((sessionId) => this.sendReplaySubscription(sessionId));
        };

        this.ws.onmessage = (event) => {
          try {
            const parsed = JSON.parse(event.data);
            this.handlers.forEach((h) => h(parsed));
          } catch (e) {
            console.error('[AlgoSphere WS] Failed to parse message', e);
          }
        };

        this.ws.onclose = () => {
          this.ws = null;
          this.isConnecting = false;
          setTimeout(() => this.connect(), this.reconnectInterval);
        };

        this.ws.onerror = (err) => {
          console.warn('[AlgoSphere WS] WebSocket encountered error', err);
          if (this.ws) this.ws.close();
        };
      } catch {
        this.isConnecting = false;
      }
    })();
  }

  private normalizeKey(symbol: string): string {
    const clean = symbol.trim();
    return clean.includes('|') ? clean : clean.toUpperCase();
  }

  public subscribe(symbols: string[]) {
    symbols.forEach((symbol) => {
      const k = this.normalizeKey(symbol);
      if (k) this.marketSymbols.add(k);
    });
    this.sendMarketSubscription();
  }

  public unsubscribe(symbols: string[]) {
    symbols.forEach((symbol) => {
      const k = this.normalizeKey(symbol);
      this.marketSymbols.delete(k);
      this.marketSymbols.delete(symbol.trim().toUpperCase());
    });
    if (this.ws?.readyState === WebSocket.OPEN) {
      this.ws.send(JSON.stringify({ action: 'unsubscribe', symbols }));
    }
  }

  private sendMarketSubscription() {
    if (this.ws?.readyState === WebSocket.OPEN && this.marketSymbols.size) {
      this.ws.send(JSON.stringify({ action: 'subscribe', symbols: Array.from(this.marketSymbols) }));
    }
  }

  private sendReplaySubscription(sessionId: string) {
    if (this.ws?.readyState === WebSocket.OPEN) {
      this.ws.send(JSON.stringify({ action: 'subscribe_replay', session_id: sessionId }));
    }
  }

  public subscribeReplay(sessionId: string) {
    this.replaySessions.add(sessionId);
    this.sendReplaySubscription(sessionId);
  }

  public unsubscribeReplay(sessionId: string) {
    this.replaySessions.delete(sessionId);
    if (this.ws?.readyState === WebSocket.OPEN) {
      this.ws.send(JSON.stringify({ action: 'unsubscribe_replay', session_id: sessionId }));
    }
  }

  public onMessage(handler: MessageHandler) {
    this.handlers.add(handler);
    return () => {
      this.handlers.delete(handler);
    };
  }
}

export const marketWS = new MarketWebSocket();
