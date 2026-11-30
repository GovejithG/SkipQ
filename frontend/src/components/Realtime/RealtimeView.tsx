import { useEffect, useRef, useState } from "react";
import { Chime, pairPrinter, SCREEN_RECEIPT, type ThermalPrinter } from "./feedback";
import { alertKind, fromSnapshot, project, type Projection } from "./projection";
import { openRealtime, type Connection, type OrderStage, type OrderView } from "./stream";

const STATUS: Record<OrderStage, string> = {
  DRAFT: "Draft",
  AWAITING_PAYMENT: "Awaiting payment",
  PAID: "Paid",
  PREPARING: "Preparing",
  READY: "Ready to collect",
  COMPLETED: "Collected",
  VOIDED: "Cancelled",
};

const actions = {
  PAID: ["PREPARING", "Start preparing"],
  PREPARING: ["READY", "Mark ready"],
  READY: ["COMPLETED", "Mark collected"],
} as const;

function total(order: OrderView) {
  return (order.total_paise / 100).toLocaleString("en-IN", {
    style: "currency", currency: order.currency,
  });
}

export type RealtimeActions = {
  advance?: (order: OrderView, status: "PREPARING" | "READY" | "COMPLETED") => Promise<void>;
  approveCash?: (order: OrderView) => Promise<void>;
};

export default function RealtimeView({
  path, advance, approveCash,
}: RealtimeActions & { path: string }) {
  const [connection, setConnection] = useState<Connection>("connecting");
  const [view, setView] = useState<Projection | null>(null);
  const [announce, setAnnounce] = useState("");
  const [audio, setAudio] = useState(false);
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  const [printer, setPrinter] = useState<ThermalPrinter | null>(null);
  const projection = useRef<Projection | null>(null);
  const chime = useRef(new Chime());

  useEffect(() => {
    projection.current = null;
    setView(null);
    setAnnounce("");
    const close = openRealtime(path, {
      connection(state) {
        setConnection(state);
        if (state === "session-ended") {
          projection.current = null;
          setView(null);
          setAnnounce("");
        }
      },
      snapshot(frame) {
        const next = fromSnapshot(frame);
        projection.current = next;
        setView(next);
      },
      event(frame) {
        const previous = projection.current;
        if (!previous) return;
        const next = project(previous, frame);
        if (next === previous) return;
        projection.current = next;
        setView(next);
        const kind = alertKind(next, frame);
        if (kind) {
          if (kind === "paid" && frame.type === "order.paid") {
            setAnnounce("Paid token #" + frame.data.token_number);
          }
          chime.current.play(kind);
        }
      },
    });
    return close;
  }, [path]);

  useEffect(() => {
    const sounds = chime.current;
    return () => sounds.close();
  }, []);

  async function enableSound() {
    const enabled = await chime.current.enable();
    setAudio(enabled);
    if (!enabled) setNotice("Sound isn’t available. Order updates will still appear here.");
  }

  async function update(order: OrderView, callback: () => Promise<void>) {
    setBusy(order.order_id);
    setNotice("");
    try {
      await callback();
    } catch {
      setNotice("Couldn’t update the order. Check the live status and try again.");
    } finally {
      setBusy(null);
    }
  }

  async function print(order: OrderView) {
    if (!printer) {
      setNotice("No printer is paired. " + SCREEN_RECEIPT);
      return;
    }
    try {
      await printer(order);
      setNotice("Receipt sent to the printer.");
    } catch {
      setNotice("Printing failed. " + SCREEN_RECEIPT);
    }
  }

  const connectionLabel = {
    connecting: "Connecting…", live: "Live updates on", reconnecting: "Reconnecting…",
    "session-ended": "Session ended. Reopen your order link or sign in again.",
  }[connection];

  return (
    <section aria-label="Realtime orders" className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p role="status">{connectionLabel}</p>
        {!audio && <button type="button" className="min-h-11 underline" onClick={() => void enableSound()}>
          Enable sound
        </button>}
      </div>
      {view?.order && (
        <article className="rounded-xl border border-slate-400 p-5">
          <p className="text-sm font-semibold">Your token</p>
          <p className="text-4xl font-bold">{view.order.token_number ? "#" + view.order.token_number : "Pending"}</p>
          <p role="status" className="mt-3 text-lg font-medium">{STATUS[view.order.status]}</p>
        </article>
      )}
      {view?.scope === "staff" && (
        <>
          {announce && <p role="status" className="rounded-lg bg-emerald-50 p-3 font-medium">{announce}</p>}
          <section aria-label="Fulfillment queue">
            <h2 className="text-lg font-semibold">Fulfillment queue</h2>
            {view.orders.length === 0 ? <p>No paid orders waiting.</p> : (
              <ul className="mt-2 grid gap-3 sm:grid-cols-2">
                {view.orders.map((order) => {
                  const action = actions[order.status as keyof typeof actions];
                  return (
                    <li key={order.order_id} className="space-y-2 rounded-lg border border-slate-400 p-3">
                      <p className="text-xl font-bold">Token #{order.token_number}</p>
                      <p>{STATUS[order.status]} · {total(order)}</p>
                      {advance && action && (
                        <button type="button" className="min-h-11 rounded-md bg-slate-900 px-3 text-white"
                          disabled={busy !== null || connection !== "live"}
                          onClick={() => void update(order, () => advance(order, action[0]))}
                        >{action[1]}</button>
                      )}
                      <button type="button" className="ml-2 min-h-11 underline" onClick={() => void print(order)}>
                        Print receipt
                      </button>
                      <details>
                        <summary className="cursor-pointer">Receipt details</summary>
                        <p>Order {order.order_id}</p>
                        {order.token_date && <p>{order.token_date}</p>}
                        <p>Total {total(order)}</p>
                      </details>
                    </li>
                  );
                })}
              </ul>
            )}
          </section>
          {approveCash && (
            <section aria-label="Cash approvals">
              <h2 className="text-lg font-semibold">Cash approvals</h2>
              {view.cashApprovals.length === 0 ? <p>No cash approvals waiting.</p> : (
                <ul className="space-y-2">
                  {view.cashApprovals.map((order) => (
                    <li key={order.order_id} className="flex items-center gap-3">
                      <span>{total(order)}</span>
                      <button type="button" className="min-h-11 underline"
                        disabled={busy !== null || connection !== "live"}
                        onClick={() => void update(order, () => approveCash(order))}
                      >Approve cash</button>
                    </li>
                  ))}
                </ul>
              )}
            </section>
          )}
          <details>
            <summary className="min-h-11 cursor-pointer">Bluetooth printer</summary>
            <form className="flex flex-wrap items-end gap-2" onSubmit={(event) => {
              event.preventDefault();
              const details = new FormData(event.currentTarget);
              const service = String(details.get("service") ?? "").trim();
              const characteristic = String(details.get("characteristic") ?? "").trim();
              void pairPrinter({ service, characteristic }).then((paired) => {
                setPrinter(() => paired);
                setNotice("Bluetooth printer paired.");
              }).catch(() => {
                setNotice("Couldn’t pair a printer. " + SCREEN_RECEIPT);
              });
            }}>
              <label className="grid">Service UUID <input required name="service" className="rounded border p-2" /></label>
              <label className="grid">Write characteristic UUID <input required name="characteristic" className="rounded border p-2" /></label>
              <button className="min-h-11 underline">Pair printer</button>
            </form>
          </details>
        </>
      )}
      {notice && <p role="status" className="rounded-lg bg-slate-100 p-3">{notice}</p>}
    </section>
  );
}
