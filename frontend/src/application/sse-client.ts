/* SSE 事件流客户端（`GET /api/events`）+ 跨标签页 `BroadcastChannel('peach-events')` 复用 + 断线自动降级轮询。
 * 多个标签页仅由单一 leader 维持一条 EventSource 长连接，其余标签页经 BroadcastChannel 零开销同步快照。 */

const EVENTS_URL = '/api/events';
const CHANNEL_NAME = 'peach-events';
const LEADER_LOCK = 'peach-sse-leader';
const RETRY_BASE_MS = 3_000;
const RETRY_MAX_MS = 30_000;

export interface SseSubscriptionOptions<T = Record<string, unknown>> {
  taskNotices?: boolean;
  allowInTest?: boolean;
  onPayload(data: T): void;
  onConnectionChange?(connected: boolean): void;
}

interface ChannelPacket<T = Record<string, unknown>> {
  type: 'event' | 'status';
  payload?: T;
  connected?: boolean;
}

/** 订阅服务端推送事件流；若当前环境无 EventSource 或连接失败，通知上层无缝退回定时轮询。 */
export function subscribeResultEvents<T = Record<string, unknown>>({
  taskNotices = false,
  allowInTest = false,
  onPayload,
  onConnectionChange,
}: SseSubscriptionOptions<T>): () => void {
  const isHappyDom = typeof navigator !== 'undefined' && /HappyDOM/i.test(navigator.userAgent || '');
  if (typeof EventSource === 'undefined' || (isHappyDom && !allowInTest)) {
    onConnectionChange?.(false);
    return () => {};
  }

  let closed = false;
  let connected = false;
  let source: EventSource | null = null;
  let retryTimer: ReturnType<typeof setTimeout> | null = null;
  let retryDelay = RETRY_BASE_MS;
  let releaseLock: (() => void) | null = null;

  const setConnected = (next: boolean) => {
    if (connected === next) return;
    connected = next;
    onConnectionChange?.(next);
  };

  let channel: BroadcastChannel | null = null;
  if (typeof BroadcastChannel !== 'undefined') {
    try {
      channel = new BroadcastChannel(CHANNEL_NAME);
      channel.onmessage = (event: MessageEvent<ChannelPacket<T>>) => {
        if (closed) return;
        const packet = event.data;
        if (!packet || typeof packet !== 'object') return;
        if (packet.type === 'event' && packet.payload) {
          setConnected(true);
          onPayload(packet.payload);
        } else if (packet.type === 'status' && typeof packet.connected === 'boolean') {
          setConnected(packet.connected);
        }
      };
    } catch {
      channel = null;
    }
  }

  const broadcast = (packet: ChannelPacket<T>) => {
    try {
      channel?.postMessage(packet);
    } catch {
      // 频道已关闭时忽略
    }
  };

  const url = taskNotices ? `${EVENTS_URL}?task_notices=1` : EVENTS_URL;

  const connect = () => {
    if (closed) return;
    try {
      const es = new EventSource(url);
      source = es;
      es.onopen = () => {
        if (closed || source !== es) { es.close(); return }
        retryDelay = RETRY_BASE_MS;
        setConnected(true);
        broadcast({ type: 'status', connected: true });
      };
      es.onmessage = (event: MessageEvent<string>) => {
        if (closed || source !== es || !event.data) return;
        try {
          const parsed = JSON.parse(event.data) as T;
          if (!parsed || typeof parsed !== 'object') return;
          retryDelay = RETRY_BASE_MS;
          setConnected(true);
          onPayload(parsed);
          broadcast({ type: 'event', payload: parsed });
        } catch {
          // 忽略非 JSON 心跳或畸形帧
        }
      };
      es.onerror = () => {
        if (source !== es) return;
        es.close();
        source = null;
        setConnected(false);
        broadcast({ type: 'status', connected: false });
        if (closed) return;
        const wait = retryDelay;
        retryDelay = Math.min(RETRY_MAX_MS, retryDelay * 2);
        retryTimer = setTimeout(() => {
          retryTimer = null;
          connect();
        }, wait);
      };
    } catch {
      setConnected(false);
    }
  };

  const locks = typeof navigator !== 'undefined' ? navigator.locks : undefined;
  if (locks && typeof locks.request === 'function' && channel) {
    // Web Locks 协调单连接 leader：leader 退出后其他标签页自动接管 SSE，避免 N 标签页 N 条长连接。
    void locks.request(LEADER_LOCK, () => new Promise<void>(resolve => {
      if (closed) { resolve(); return }
      releaseLock = resolve;
      connect();
    })).catch(() => {
      if (!closed && !source) connect();
    });
  } else {
    connect();
  }

  return () => {
    closed = true;
    if (retryTimer != null) clearTimeout(retryTimer);
    if (source) {
      source.close();
      source = null;
    }
    if (connected) broadcast({ type: 'status', connected: false });
    releaseLock?.();
    releaseLock = null;
    try { channel?.close() } catch { /* ignore */ }
    channel = null;
  };
}
