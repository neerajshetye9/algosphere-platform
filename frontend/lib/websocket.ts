type MessageHandler = (data: any) => void;

class MarketWebSocket {
  private ws: WebSocket | null = null;
  private url: string;
  private handlers: Set<MessageHandler> = new Set();
  private reconnectInterval = 3000;
  private isConnecting = false;

  constructor() {
    this.url = process.env.NEXT_PUBLIC_WS_URL || 'ws://127.0.0.1:8000/ws/market';
  }

  public connect() {
    if (typeof window === 'undefined' || this.ws || this.isConnecting) return;
    this.isConnecting = true;

    try {
      this.ws = new WebSocket(this.url);

      this.ws.onopen = () => {
        this.isConnecting = false;
        console.log('[AlgoSphere WS] Connected to market stream');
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
    } catch (e) {
      this.isConnecting = false;
    }
  }

  public subscribe(symbols: string[]) {
    if (this.ws && this.ws.readyState === WebSocket.OPEN) {
      this.ws.send(JSON.stringify({ action: 'subscribe', symbols }));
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
