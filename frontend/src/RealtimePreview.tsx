import { useEffect, useRef, useState, type FormEvent } from "react";
import RealtimeView from "./components/Realtime/RealtimeView";
import type { OrderView } from "./components/Realtime/stream";

type StaffSession = { shop_id: string; role: "CASHIER" | "KITCHEN" };
const headers = { "Content-Type": "application/json", "X-SkipQ-CSRF": "1" };

async function mutate(path: string, method: string, body: object, idempotencyKey?: string) {
  const response = await fetch(path, {
    method, headers: idempotencyKey ? { ...headers, "Idempotency-Key": idempotencyKey } : headers,
    credentials: "include", body: JSON.stringify(body),
  });
  if (!response.ok) throw new Error("Request failed");
  return response.json();
}

function StaffPreview() {
  const [session, setSession] = useState<StaffSession | null>(null);
  const [loading, setLoading] = useState(true);
  const [notice, setNotice] = useState("");
  const cashKeys = useRef(new Map<string, string>());

  useEffect(() => {
    const cancel = new AbortController();
    void fetch("/api/pos/auth/session", { credentials: "include", signal: cancel.signal })
      .then(async (response) => {
        if (response.ok && !cancel.signal.aborted) setSession(await response.json());
      })
      .catch(() => {})
      .finally(() => { if (!cancel.signal.aborted) setLoading(false); });
    return () => cancel.abort();
  }, []);

  async function submit(event: FormEvent<HTMLFormElement>, mode: "pair" | "login") {
    event.preventDefault();
    const entries = new FormData(event.currentTarget);
    const form = event.currentTarget;
    try {
      const result = await mutate("/api/pos/auth/" + mode, "POST", Object.fromEntries(entries));
      form.reset();
      if (mode === "login") {
        setSession(result);
        setNotice("");
      } else {
        setNotice("Device paired. Sign in with your staff PIN.");
      }
    } catch {
      setNotice(mode === "pair" ? "Couldn’t pair this device." : "Couldn’t sign in. Check the shop, device, and PIN.");
    }
  }

  async function approve(order: OrderView) {
    const identifier = [order.order_id, order.version].join(":");
    const key = cashKeys.current.get(identifier) ?? crypto.randomUUID();
    cashKeys.current.set(identifier, key);
    await mutate("/api/pos/orders/" + encodeURIComponent(order.order_id) + "/cash-approval", "POST", {
      version: order.version, amount_paise: order.total_paise,
    }, key);
    cashKeys.current.delete(identifier);
  }

  if (loading) return <p>Checking the staff session…</p>;
  if (session) {
    return (
      <RealtimeView key={session.shop_id + session.role} path="/ws/pos/queue"
        advance={session.role === "KITCHEN" ? async (order, status) => {
          await mutate("/api/pos/orders/" + encodeURIComponent(order.order_id) + "/status", "PATCH", {
            status, version: order.version,
          });
        } : undefined}
        approveCash={session.role === "CASHIER" ? approve : undefined}
      />
    );
  }
  return (
    <section className="space-y-4">
      <form className="grid max-w-sm gap-3" onSubmit={(event) => void submit(event, "pair")}>
        <h2 className="font-semibold">Pair this device</h2>
        <label className="grid">Shop ID <input required name="shop_id" className="rounded border p-2" /></label>
        <label className="grid">Enrollment code <input required name="enrollment_code" type="password" className="rounded border p-2" /></label>
        <button className="min-h-11 rounded border">Pair device</button>
      </form>
      <form className="grid max-w-sm gap-3" onSubmit={(event) => void submit(event, "login")}>
        <h2 className="font-semibold">Staff sign-in</h2>
        <label className="grid">Shop ID <input required name="shop_id" className="rounded border p-2" /></label>
        <label className="grid">Staff ID <input required name="staff_id" className="rounded border p-2" /></label>
        <label className="grid">PIN <input required name="pin" type="password" inputMode="numeric" className="rounded border p-2" /></label>
        <button className="min-h-11 rounded border">Sign in</button>
      </form>
      {notice && <p role="status">{notice}</p>}
    </section>
  );
}

export default function RealtimePreview({ orderId }: { orderId?: string }) {
  return (
    <main className="mx-auto max-w-3xl space-y-6 px-5 py-8 text-slate-950">
      <h1 className="text-2xl font-semibold">{orderId ? "Order status preview" : "Staff queue preview"}</h1>
      {orderId ? <RealtimeView path={"/ws/order/" + encodeURIComponent(orderId)} /> : <StaffPreview />}
    </main>
  );
}
