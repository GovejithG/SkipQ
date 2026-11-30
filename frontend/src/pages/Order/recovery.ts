import { ApiError } from "../../lib/api";
import type { OrderView } from "../../components/Realtime/stream";

export const ACTIVE_ORDER_KEY = "skipq.active-order";
const ID = /^[a-zA-Z0-9_-]{1,32}$/;
export type ActiveOrder = { shop_id: string; order_id: string };
export type PaymentOrder = OrderView & {
  qr?: { qr_id: string; display_url: string; expires_at: string; provider: "mock" | "razorpay" } | null;
  expires_at?: string | null;
  payment_verification?: string | null;
  void_reason?: string | null;
  sanity_flag?: boolean;
};

export function persistOrder(storage: Storage, pointer: ActiveOrder | null) {
  try {
    if (pointer) storage.setItem(ACTIVE_ORDER_KEY, JSON.stringify({
      shop_id: pointer.shop_id, order_id: pointer.order_id,
    }));
    else storage.removeItem(ACTIVE_ORDER_KEY);
  } catch {
    // A blocked browser store should leave the current in-memory order usable.
  }
}

export function readOrderPointer(storage: Storage, shop: string): ActiveOrder | null {
  try {
    const raw = storage.getItem(ACTIVE_ORDER_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as Partial<ActiveOrder> | null;
    if (parsed?.shop_id === shop && typeof parsed.order_id === "string" && ID.test(parsed.order_id)) {
      return { shop_id: shop, order_id: parsed.order_id };
    }
  } catch {
    // Drop malformed or untrusted data below.
  }
  persistOrder(storage, null);
  return null;
}

export function isTerminal(status: PaymentOrder["status"]) {
  return status === "COMPLETED" || status === "VOIDED";
}

export async function restoreOrder(storage: Storage, shop: string, fetchOrder: (id: string) => Promise<PaymentOrder>) {
  const pointer = readOrderPointer(storage, shop);
  if (!pointer) return null;
  try {
    const order = await fetchOrder(pointer.order_id);
    if (order.shop_id !== shop || order.order_id !== pointer.order_id || order.status === "DRAFT") {
      persistOrder(storage, null);
      return null;
    }
    if (isTerminal(order.status)) persistOrder(storage, null);
    return order;
  } catch (error) {
    if (error instanceof ApiError && [401, 403, 404].includes(error.status)) {
      persistOrder(storage, null);
    }
    throw error;
  }
}

export function liveQr(order: PaymentOrder, now = Date.now()) {
  if (order.status !== "AWAITING_PAYMENT" || !order.qr) return null;
  return Date.parse(order.qr.expires_at) > now ? order.qr : null;
}
