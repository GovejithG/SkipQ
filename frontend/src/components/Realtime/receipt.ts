import { tokenLabel } from "../../lib/api";
import type { OrderView, TicketItem } from "./stream";

export type PrintKind = "receipt" | "kitchen";

export function ticketNotes(item: TicketItem) {
  return [...item.modifiers, ...(item.takeaway ? ["Parcel"] : [])];
}

export function formatEscPos(order: OrderView, kind: PrintKind = "receipt"): Uint8Array {
  const safe = (value: string) => value.replace(/[^\x20-\x7e]/g, "?");
  const lines = [
    kind === "kitchen" ? "SKIPQ KITCHEN" : "SKIPQ",
    "Token " + tokenLabel(order.token_number),
    ...(order.order_id.match(/.{1,26}/gu) ?? []).map((part, index) => (index ? "      " : "Order ") + safe(part)),
    safe(order.token_date ?? ""),
    ...(order.items ?? []).flatMap((item) => {
      const wrap = (value: string) => safe(value).match(/.{1,30}/g) ?? [];
      return [...wrap(item.quantity + " x " + item.item_label),
        ...ticketNotes(item).flatMap((note) => wrap("  " + note))];
    }),
    ...(kind === "receipt" ? ["INR " + (order.total_paise / 100).toFixed(2)] : []),
    "",
  ];
  const body = new TextEncoder().encode(lines.join("\n"));
  const result = new Uint8Array(body.length + 5);
  result.set([0x1b, 0x40]);
  result.set(body, 2);
  result.set([0x1b, 0x64, 3], body.length + 2);
  return result;
}
