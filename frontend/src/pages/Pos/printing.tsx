import { useEffect, useRef, useState } from "react";
import Modal from "../../components/Modal";
import { pairPrinter, type ThermalPrinter, type ThermalProfile } from "../../components/Realtime/feedback";
import { ticketNotes, type PrintKind } from "../../components/Realtime/receipt";
import type { OrderView, TicketItem } from "../../components/Realtime/stream";
import { rupees, tokenLabel } from "../../lib/api";

const PROFILE_KEY = "skipq.pos-printer";

export type PrintJob =
  | { phase: "idle" }
  | { phase: "printing" | "printed" | "failed" | "browser-only"; order: OrderView; kind: PrintKind };

export function TicketItems({ items }: { items?: TicketItem[] }) {
  if (!items?.length) return <p className="ticket-notes">Item details unavailable.</p>;
  return <ul className="ticket-items" aria-label="Order items">
    {items.map((item, index) => {
      const notes = ticketNotes(item);
      return <li key={index}>
        <b className="mono">{item.quantity}×</b>
        <div><strong>{item.item_label}</strong>
          {notes.length > 0 && <p className="ticket-notes">{notes.join(" · ")}</p>}
        </div>
      </li>;
    })}
  </ul>;
}

export function usePrintFeedback(connectPrinter = pairPrinter) {
  const [ready, setReady] = useState(false);
  const [connectOpen, setConnectOpen] = useState(false);
  const [connecting, setConnecting] = useState(false);
  const [job, setJob] = useState<PrintJob>({ phase: "idle" });
  const [connectionError, setConnectionError] = useState("");
  const printer = useRef<ThermalPrinter | null>(null);
  const operation = useRef(false);
  const expiry = useRef<number | undefined>(undefined);
  const lastProfile = useRef<ThermalProfile | null>(null);

  useEffect(() => {
    try {
      const value = JSON.parse(localStorage.getItem(PROFILE_KEY) ?? "null");
      if (typeof value?.service === "string" && typeof value?.characteristic === "string") lastProfile.current = value;
    } catch {}
    return () => window.clearTimeout(expiry.current);
  }, []);

  async function print(order: OrderView, kind: PrintKind = "receipt", device = printer.current) {
    if (operation.current) return;
    window.clearTimeout(expiry.current);
    if (order.items?.some((item) => [item.item_label, ...item.modifiers].some((text) => /[^\x20-\x7e]/.test(text)))) {
      setJob({ phase: "browser-only", order, kind });
      return;
    }
    if (!device) { setJob({ phase: "failed", order, kind }); return; }
    operation.current = true;
    setJob({ phase: "printing", order, kind });
    try {
      await device(order, kind);
      setJob({ phase: "printed", order, kind });
      expiry.current = window.setTimeout(() => setJob({ phase: "idle" }), 2000);
    } catch {
      printer.current = null;
      setReady(false);
      setJob({ phase: "failed", order, kind });
    } finally { operation.current = false; }
  }

  async function connect(profile?: ThermalProfile, retry?: { order: OrderView; kind: PrintKind }) {
    if (operation.current) return;
    const selected = profile ?? lastProfile.current;
    if (!selected) { setConnectOpen(true); return; }
    operation.current = true;
    setConnecting(true);
    setConnectionError("");
    let linked: ThermalPrinter | undefined;
    try {
      linked = await connectPrinter(selected);
      printer.current = linked;
      lastProfile.current = selected;
      setReady(true);
      setConnectOpen(false);
      try { localStorage.setItem(PROFILE_KEY, JSON.stringify(selected)); } catch {}
    } catch {
      setConnectOpen(true);
      setConnectionError("Couldn’t connect to the printer. Check the Bluetooth profile and try again.");
    } finally {
      setConnecting(false);
      operation.current = false;
    }
    if (linked && retry) await print(retry.order, retry.kind, linked);
  }

  return { ready, connectOpen, connecting, connectionError, job, print, connect, closeConnect: () => setConnectOpen(false),
    closeJob: () => setJob({ phase: "idle" }) };
}

export function PrinterPill({ printing }: { printing: ReturnType<typeof usePrintFeedback> }) {
  return <div className="printer-controls target-row">
    <span className={"printer-pill " + (printing.ready ? "connected" : "")}>
      <i aria-hidden="true" />{printing.ready ? "Printer: Ready" : "No Printer"}
    </span>
    {!printing.ready && <button className="button secondary" disabled={printing.connecting} onClick={() => void printing.connect()}>
      {printing.connecting ? "Connecting…" : "Connect"}
    </button>}
  </div>;
}

export function PrintOverlays({ printing }: { printing: ReturnType<typeof usePrintFeedback> }) {
  const { job } = printing;
  return <>
    {job.phase === "printed" && <div className="toast green" role="status">
      Token {tokenLabel(job.order.token_number)} printed
    </div>}
    {(job.phase === "failed" || job.phase === "browser-only") && !printing.connectOpen &&
      <Modal title={job.kind === "kitchen" ? "Kitchen ticket preview" : "Receipt preview"} onClose={printing.closeJob} className="receipt-dialog">
      <p className="inline-alert amber" role="alert">{job.phase === "browser-only"
        ? "Use Browser Print to preserve the characters on this ticket."
        : "Bluetooth print failed — receipt kept on screen"}</p>
      <article className="thermal receipt-58 print-receipt" aria-label={job.kind === "kitchen" ? "58 mm kitchen ticket" : "58 mm receipt"}>
        <strong>{job.kind === "kitchen" ? "SKIPQ KITCHEN" : "SKIPQ"}</strong>
        <div className="slip-number mono">{tokenLabel(job.order.token_number)}</div>
        <span className="mono">{job.order.token_date}</span>
        <span className="receipt-order mono">{job.order.order_id}</span>
        <TicketItems items={job.order.items} />
        {job.kind === "receipt" && <div className="receipt-total"><span>Total</span><b className="mono">{rupees(job.order.total_paise)}</b></div>}
      </article>
      <div className="target-row">
        {job.phase === "failed" && <button className="button secondary" disabled={printing.connecting}
          onClick={() => void printing.connect(undefined, job)}>Retry</button>}
        <button className="button primary" onClick={() => window.print()}>Browser Print</button>
      </div>
    </Modal>}
    {printing.connectOpen && <Modal title="Connect receipt printer" onClose={printing.closeConnect}>
      {printing.connectionError && <p className="inline-alert amber" role="alert">{printing.connectionError}</p>}
      <form className="fields" onSubmit={(event) => {
        event.preventDefault();
        const values = new FormData(event.currentTarget);
        void printing.connect({ service: String(values.get("service")).trim(), characteristic: String(values.get("characteristic")).trim() },
          job.phase === "failed" ? job : undefined);
      }}>
        <label>Service UUID<input name="service" required /></label>
        <label>Writable characteristic UUID<input name="characteristic" required /></label>
        <button className="button primary" disabled={printing.connecting}>{printing.connecting ? "Connecting…" : "Pair printer"}</button>
      </form>
    </Modal>}
  </>;
}
