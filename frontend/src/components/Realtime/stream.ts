export type OrderStage = "DRAFT" | "AWAITING_PAYMENT" | "PAID" | "PREPARING" | "READY" | "COMPLETED" | "VOIDED";
export type TicketItem = {
  item_label: string;
  quantity: number;
  modifiers: string[];
  takeaway: boolean;
};
export type OrderView = {
  order_id: string;
  shop_id: string;
  status: OrderStage;
  version: number;
  currency: string;
  total_paise: number;
  token_number: number | null;
  token_date: string | null;
  payment_method: "UPI" | "CASH" | null;
  items?: TicketItem[];
};

export type Snapshot = {
  type: "stream.snapshot";
  last_event_id: string;
  data: OrderView | { orders: OrderView[]; cash_approvals: OrderView[] };
};

type EventBase = {
  event_id: string;
  order_id: string | null;
  order_version: number | null;
  replayed: boolean;
};

export type StockChange = { item_id: string; in_stock: boolean; catalog_revision: number };

export type StreamEvent = EventBase & (
  | { type: "order.paid" | "order.status_changed" | "cash_approval.requested"; data: OrderView }
  | { type: "cash_approval.closed"; data: { outcome: "VOIDED" } }
  | { type: "menu.stock_changed"; data: StockChange }
);

type Checkpoint = { type: "stream.checkpoint"; last_event_id: string };
export type Connection = "connecting" | "live" | "reconnecting" | "session-ended";

type Callbacks = {
  connection: (state: Connection) => void;
  snapshot: (frame: Snapshot) => void;
  event: (frame: StreamEvent) => void;
};

const EVENT_TYPES = new Set([
  "order.paid", "order.status_changed", "cash_approval.requested", "cash_approval.closed", "menu.stock_changed",
]);

export function openRealtime(path: string, callbacks: Callbacks): () => void {
  let cursor: string | undefined;
  let websocket: WebSocket | undefined;
  let timer: number | undefined;
  let stopped = false;
  let attempts = 0;
  const seen = new Set<string>();

  function retry() {
    if (stopped) return;
    callbacks.connection("reconnecting");
    const wait = Math.min(15_000, 350 * (2 ** Math.min(attempts, 8)));
    timer = window.setTimeout(connect, Math.round(wait * (0.75 + Math.random() * 0.5)));
    attempts += 1;
  }

  function connect() {
    if (stopped) return;
    const url = new URL(path, window.location.origin);
    url.protocol = url.protocol === "https:" ? "wss:" : "ws:";
    if (cursor) url.searchParams.set("last_event_id", cursor);
    const socket = new WebSocket(url);
    websocket = socket;
    socket.onmessage = (message) => {
      if (stopped || socket !== websocket || typeof message.data !== "string") return;
      let parsed: Snapshot | Checkpoint | StreamEvent;
      try {
        parsed = JSON.parse(message.data);
      } catch {
        return;
      }
      if (!parsed || typeof parsed.type !== "string") return;
      if (parsed.type === "stream.snapshot" || parsed.type === "stream.checkpoint") {
        if (typeof parsed.last_event_id !== "string") return;
        if (parsed.type === "stream.snapshot") {
          if (!parsed.data || typeof parsed.data !== "object") return;
          callbacks.snapshot(parsed);
          seen.clear();
        }
        cursor = parsed.last_event_id;
        attempts = 0;
        callbacks.connection("live");
      } else if (EVENT_TYPES.has(parsed.type) && typeof parsed.event_id === "string" && !seen.has(parsed.event_id)) {
        callbacks.event(parsed);
        seen.add(parsed.event_id);
        if (seen.size > 1024) seen.delete(seen.values().next().value!);
        cursor = parsed.event_id;
      }
    };
    socket.onclose = ({ code }) => {
      if (stopped || socket !== websocket) return;
      if (code === 4401 || code === 4403 || code === 4404) {
        callbacks.connection("session-ended");
        return;
      }
      if (code === 4400) {
        cursor = undefined;
        seen.clear();
      }
      retry();
    };
  }

  callbacks.connection("connecting");
  connect();
  return () => {
    stopped = true;
    window.clearTimeout(timer);
    websocket?.close();
  };
}
