// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import RealtimeView from "./RealtimeView";
import { Chime, pairPrinter, SCREEN_RECEIPT } from "./feedback";
import { fromSnapshot, project } from "./projection";
import { openRealtime, type OrderStage, type OrderView } from "./stream";

const path = "/ws/pos/queue";
const sample: OrderView = {
  order_id: "order-1", shop_id: "shop-1", version: 2, status: "PAID", currency: "INR",
  total_paise: 6000, payment_method: "CASH", token_number: 7, token_date: "2026-11-29",
};

function queue(orders: OrderView[] = []) {
  return { type: "stream.snapshot" as const, last_event_id: "initial-cursor",
           data: { orders, cash_approvals: [] } };
}

function update(status: OrderStage, version: number, options: { id?: string; replayed?: boolean } = {}) {
  return {
    type: status === "PAID" ? "order.paid" as const : "order.status_changed" as const,
    event_id: options.id ?? "event-" + version,
    order_id: sample.order_id,
    order_version: version,
    replayed: options.replayed ?? false,
    data: { ...sample, status, version },
  };
}

class Socket {
  static connections: Socket[] = [];
  onmessage?: (message: { data: string }) => void;
  onclose?: (message: { code: number }) => void;

  constructor(readonly url: URL) { Socket.connections.push(this); }

  receive(message: unknown) { this.onmessage?.({ data: JSON.stringify(message) }); }
  disconnect(code = 1006) { this.onclose?.({ code }); }
  close() { this.disconnect(1000); }
}

let root: Root | null;
let host: HTMLDivElement;

beforeEach(() => {
  vi.stubGlobal("WebSocket", Socket);
  Socket.connections = [];
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  host = document.createElement("div");
  document.body.append(host);
  root = null;
});

afterEach(async () => {
  if (root) await act(async () => root?.unmount());
  host.remove();
  Reflect.deleteProperty(navigator, "bluetooth");
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

it("reconnects using the last applied cursor and drops repeated event IDs", async () => {
  vi.useFakeTimers();
  const callbacks = { connection: vi.fn(), snapshot: vi.fn(), event: vi.fn() };
  const stop = openRealtime(path, callbacks);
  Socket.connections[0].receive(queue());
  Socket.connections[0].receive(update("PAID", 2));
  Socket.connections[0].disconnect();
  await vi.advanceTimersByTimeAsync(500);
  expect(Socket.connections[1].url.searchParams.get("last_event_id")).toBe("event-2");
  Socket.connections[1].receive(update("PAID", 2));
  Socket.connections[1].receive(update("PREPARING", 3, { replayed: true }));
  Socket.connections[1].receive({ type: "stream.checkpoint", last_event_id: "caught-up" });
  expect(callbacks.event).toHaveBeenCalledTimes(2);
  expect(callbacks.connection.mock.lastCall).toEqual(["live"]);
  Socket.connections[1].disconnect(4400);
  await vi.advanceTimersByTimeAsync(500);
  expect(Socket.connections[2].url.searchParams.has("last_event_id")).toBe(false);
  stop();
});

it("keeps monotonic order versions and removes collected tokens from the queue", () => {
  let view = fromSnapshot(queue([sample]));
  view = project(view, update("READY", 4));
  expect(view.orders[0].status).toBe("READY");
  expect(project(view, update("PREPARING", 3))).toBe(view);
  view = project(view, update("COMPLETED", 5));
  expect(view.orders).toEqual([]);
  expect(project(view, update("READY", 4))).toBe(view);
});

it("shows a paid token once, runs the Kitchen action, and leaves the receipt visible without a printer", async () => {
  const play = vi.spyOn(Chime.prototype, "play").mockReturnValue(false);
  const advance = vi.fn(async () => {});
  root = createRoot(host);
  await act(async () => root?.render(<RealtimeView path={path} advance={advance} />));
  await act(async () => {
    Socket.connections[0].receive(queue());
    Socket.connections[0].receive(update("PAID", 2));
    Socket.connections[0].receive(update("PAID", 2));
  });
  expect(host.textContent).toContain("Paid token #7");
  expect(play).toHaveBeenCalledExactlyOnceWith("paid");

  const action = [...host.querySelectorAll("button")].find((button) => button.textContent === "Start preparing")!;
  await act(async () => action.click());
  expect(advance).toHaveBeenCalledExactlyOnceWith(sample, "PREPARING");
  const print = [...host.querySelectorAll("button")].find((button) => button.textContent === "Print receipt")!;
  await act(async () => print.click());
  expect(host.textContent).toContain(SCREEN_RECEIPT);
  expect(host.textContent).toContain("Order order-1");
  expect(host.textContent).toContain("Token #7");
});

it("shows a replayed ready state without a chime and alerts once for a new ready transition", async () => {
  const play = vi.spyOn(Chime.prototype, "play").mockReturnValue(false);
  root = createRoot(host);
  await act(async () => root?.render(<RealtimeView path="/ws/order/order-1" />));
  await act(async () => {
    Socket.connections[0].receive({
      type: "stream.snapshot", last_event_id: "initial", data: { ...sample, status: "PREPARING" },
    });
    Socket.connections[0].receive(update("READY", 3, { replayed: true }));
  });
  expect(host.textContent).toContain("Ready to collect");
  expect(play).not.toHaveBeenCalled();
  await act(async () => {
    Socket.connections[0].receive(update("READY", 4));
    Socket.connections[0].receive(update("READY", 4));
  });
  expect(play).toHaveBeenCalledExactlyOnceWith("ready");
  await act(async () => Socket.connections[0].disconnect(4401));
  expect(host.textContent).toContain("Session ended");
  expect(host.textContent).not.toContain("Your token");
});

it("uses the configured BLE write characteristic and reports a failed connection", async () => {
  const chunks: number[] = [];
  const characteristic = {
    properties: { write: true },
    async writeValueWithResponse(data: Uint8Array) { chunks.push(...data); },
  };
  const server = {
    connected: true,
    async connect() { return this; },
    async getPrimaryService() { return { getCharacteristic: async () => characteristic }; },
  };
  Object.defineProperty(navigator, "bluetooth", {
    value: { requestDevice: async () => ({ gatt: server }) }, configurable: true,
  });
  const print = await pairPrinter({ service: "test-service", characteristic: "test-write" });
  await print(sample);
  expect(chunks.slice(0, 2)).toEqual([27, 64]);
  expect(new TextDecoder().decode(Uint8Array.from(chunks.slice(2)))).toContain("Token #007");
  server.connected = false;
  await expect(print(sample)).rejects.toThrow("disconnected");
});
