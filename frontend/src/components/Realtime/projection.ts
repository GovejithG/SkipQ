import type { OrderView, Snapshot, StockChange, StreamEvent } from "./stream";

export type Projection = {
  scope: "staff" | "order";
  orders: OrderView[];
  cashApprovals: OrderView[];
  order: OrderView | null;
  versions: Map<string, number>;
  stockChanges: Map<string, StockChange>;
};

export function fromSnapshot(frame: Snapshot): Projection {
  const data = frame.data;
  const staff = "orders" in data;
  const order = staff ? null : data;
  const orders = staff ? data.orders : [];
  const cashApprovals = staff ? data.cash_approvals : [];
  const current = [...orders, ...cashApprovals, ...(order ? [order] : [])];
  return {
    scope: staff ? "staff" : "order", orders, cashApprovals, order,
    versions: new Map(current.map((item) => [item.order_id, item.version])),
    stockChanges: new Map(),
  };
}

function upsert(orders: OrderView[], order: OrderView): OrderView[] {
  return orders.some((item) => item.order_id === order.order_id)
    ? orders.map((item) => item.order_id === order.order_id ? order : item)
    : [...orders, order];
}

export function project(view: Projection, event: StreamEvent): Projection {
  if (event.type === "menu.stock_changed") {
    const current = view.stockChanges.get(event.data.item_id);
    if (view.scope !== "staff" || (current && current.catalog_revision >= event.data.catalog_revision)) {
      return view;
    }
    const stockChanges = new Map(view.stockChanges);
    stockChanges.set(event.data.item_id, event.data);
    return { ...view, stockChanges };
  }
  if (event.type === "cash_approval.closed") {
    const cashApprovals = view.cashApprovals.filter((item) => item.order_id !== event.order_id);
    return cashApprovals.length !== view.cashApprovals.length ? { ...view, cashApprovals } : view;
  }

  const order = event.data;
  if (!order || !Number.isInteger(order.version) ||
      order.version <= (view.versions.get(order.order_id) ?? 0)) return view;
  const versions = new Map(view.versions);
  versions.set(order.order_id, order.version);
  if (view.scope === "order") {
    if (view.order?.order_id !== order.order_id || event.type === "cash_approval.requested") return view;
    return { ...view, order: { ...view.order, ...order }, versions };
  }
  if (event.type === "cash_approval.requested") {
    return { ...view, cashApprovals: upsert(view.cashApprovals, order), versions };
  }
  const active = order.status === "PAID" || order.status === "PREPARING" || order.status === "READY";
  return {
    ...view, versions,
    orders: active ? upsert(view.orders, order) : view.orders.filter((item) => item.order_id !== order.order_id),
    cashApprovals: view.cashApprovals.filter((item) => item.order_id !== order.order_id),
  };
}

export function alertKind(view: Projection, event: StreamEvent): "paid" | "ready" | null {
  if (event.replayed) return null;
  if (view.scope === "staff" && event.type === "order.paid") return "paid";
  if (view.scope === "order" && event.type === "order.status_changed" && event.data.status === "READY") return "ready";
  return null;
}
