import { useEffect, useRef, useState, type FormEvent } from "react";
import Modal from "../../components/Modal";
import PinInput from "../../components/PinInput";
import { useFeed } from "../../components/Realtime/useFeed";
import type { OrderView } from "../../components/Realtime/stream";
import { routeGuard, RouteGuard, type Role } from "../../components/RouteGuards/RouteGuards";
import { itemName } from "../../components/TapFallbackMenu/TapFallbackMenu";
import { api, ApiError, errorText, issue, rupees, tokenLabel } from "../../lib/api";
import { groupMenu, type Catalog } from "../../lib/menu";
import { navigate } from "../../lib/navigation";
import { PrinterPill, PrintOverlays, TicketItems, usePrintFeedback } from "./printing";

type Staff = { shop_id: string; role: Role; user_id: string };
type PairedDevice = { shop_id: string; shop_name: string };
const NEXT = {
  PAID: ["PREPARING", "Start preparing"],
  PREPARING: ["READY", "Mark ready"],
  READY: ["COMPLETED", "Mark collected"],
} as const;

async function readPairing() {
  try { return await api<PairedDevice>("/api/pos/auth/device"); }
  catch (error) {
    if (error instanceof ApiError && error.status === 401) return null;
    throw error;
  }
}

function PosSignIn({ onSignIn }: { onSignIn: (session: Staff) => void }) {
  const [showPairing, setShowPairing] = useState(false);
  const [paired, setPaired] = useState<PairedDevice | null | undefined>();
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    let open = true;
    void readPairing().then((device) => { if (open) setPaired(device); }).catch(() => {
      if (!open) return;
      setPaired(null);
      setNotice("Couldn’t check device pairing. Check your connection and reload to try again.");
    });
    return () => { open = false; };
  }, []);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const values = Object.fromEntries(new FormData(form));
    setBusy(true);
    setNotice("");
    try {
      if (showPairing) {
        values.enrollment_code = String(values.enrollment_code).trim();
        await issue("/api/pos/auth/pair", "POST", values);
        const device = await readPairing().catch(() => null);
        setPaired(device);
        setShowPairing(false);
        setNotice(device ? "Device paired. You can sign in now." : "Couldn’t confirm the pairing. Reload before requesting another device code.");
      } else if (paired) {
        onSignIn(await issue<Staff>("/api/pos/auth/login", "POST", {
          ...values, shop_id: paired.shop_id,
        }));
      }
    } catch (error) {
      setNotice(errorText(error));
      if (!showPairing && paired && error instanceof ApiError && error.status === 401) {
        await readPairing().then((device) => {
          setPaired(device);
          if (!device) setNotice("This device is no longer paired. Pair it again to sign in.");
        }).catch(() => {});
      }
    }
    finally { setBusy(false); }
  }
  function switchMode() {
    setShowPairing(!showPairing);
    setNotice("");
  }
  return <section className="auth-panel">
    <div className="brand"><strong>Skip<span>Q</span></strong> <span>Counter POS</span></div>
    <h1>{showPairing ? "Pair this device" : "Staff sign-in"}</h1>
    {!showPairing && paired && <div className="target-row">
      <span className="pos-device-badge">Paired to {paired.shop_name}</span>
      <button type="button" className="auth-toggle" disabled={busy} onClick={switchMode}>Switch device</button>
    </div>}
    {paired === undefined && <p className="pos-auth-hint" role="status">Checking device pairing…</p>}
    {!showPairing && paired === null && <p>Pair this browser before signing in.</p>}
    {(showPairing || paired) && <form className="fields" key={showPairing ? "pair" : "login"}
      onSubmit={(event) => void submit(event)}>
      {showPairing ? <label>Enrollment code<input name="enrollment_code" type="password" required /></label> : <>
        <label>Staff ID<input name="staff_id" required /></label>
        <PinInput label="Staff PIN" />
      </>}
      <button className="button primary" disabled={busy}>{busy ? "Please wait…" : showPairing ? "Pair device" : "Sign in"}</button>
    </form>}
    {notice && <p role="status" className="inline-alert amber">{notice}</p>}
    {paired !== undefined && (showPairing || !paired) && <div className="pos-auth-footer">
      <button className="button secondary" disabled={busy} onClick={switchMode}>
        {showPairing ? "Back to sign-in" : "Pair a new device"}
      </button>
      <p className="pos-auth-hint">Need a Staff ID or device code? Create it in Owner /admin -&gt; Staff &amp; devices.</p>
    </div>}
  </section>;
}

function Workspace({ session, leave, initialSimulation }: { session: Staff; leave: () => void; initialSimulation: string }) {
  const cashier = session.role === "CASHIER";
  const [shopName, setShopName] = useState(session.shop_id);
  const feed = useFeed("/ws/pos/queue");
  const printing = usePrintFeedback();
  const [catalog, setCatalog] = useState<Catalog | null>(null);
  const [search, setSearch] = useState("");
  const [notice, setNotice] = useState("");
  const [pending, setPending] = useState<string | null>(null);
  const [voidOrder, setVoidOrder] = useState<OrderView | null>(null);
  const [simulation, setSimulation] = useState(initialSimulation);
  const [simulationOpen, setSimulationOpen] = useState(Boolean(initialSimulation));
  const stock = useRef<HTMLInputElement>(null);
  const cashButton = useRef<HTMLButtonElement>(null);
  const kitchenButton = useRef<HTMLButtonElement>(null);
  const keys = useRef(new Map<string, string>());
  const orders = feed.view?.orders ?? [];
  const cash = feed.view?.cashApprovals ?? [];
  const available = feed.connection === "live";

  useEffect(() => {
    let active = true;
    void readPairing().then((device) => {
      if (active && device?.shop_id === session.shop_id) setShopName(device.shop_name);
    }).catch(() => {});
    return () => { active = false; };
  }, [session.shop_id]);

  async function originMenu() {
    try { setCatalog(await api<Catalog>("/api/pos/menu")); }
    catch (error) { setNotice(errorText(error)); }
  }
  useEffect(() => {
    if (!cashier || !available) return;
    void originMenu();
    window.addEventListener("focus", originMenu);
    return () => window.removeEventListener("focus", originMenu);
  }, [cashier, available]);
  useEffect(() => { if (feed.connection === "session-ended") leave(); }, [feed.connection, leave]);
  useEffect(() => {
    const shortcuts = (event: KeyboardEvent) => {
      const target = event.target;
      if (event.repeat || event.altKey || event.ctrlKey || event.metaKey ||
        (target instanceof HTMLElement && target.closest("input, textarea, select, [contenteditable='true'], dialog"))) return;
      const shortcut = cashier ? (event.key === "F2" ? stock.current : event.key === "F4" ? cashButton.current : null)
        : event.key === "F6" ? kitchenButton.current : null;
      if (shortcut) { event.preventDefault(); shortcut.focus(); }
    };
    window.addEventListener("keydown", shortcuts);
    return () => window.removeEventListener("keydown", shortcuts);
  }, [cashier]);

  async function act(id: string, action: () => Promise<unknown>) {
    if (pending) return;
    setPending(id);
    setNotice("");
    try { await action(); }
    catch (error) {
      if (error instanceof ApiError && error.status === 401) leave();
      else setNotice(errorText(error));
    } finally { setPending(null); }
  }
  function actionKey(name: string) {
    const known = keys.current.get(name);
    if (known) return known;
    const next = crypto.randomUUID();
    keys.current.set(name, next);
    return next;
  }
  function confirmCash(order: OrderView) {
    return act(order.order_id, () => issue("/api/pos/orders/" + order.order_id + "/cash-approval", "POST",
      { version: order.version, amount_paise: order.total_paise }, actionKey("cash:" + order.order_id + ":" + order.version)));
  }

  return <>
    <header className="pos-header">
      <div className="brand"><strong>Skip<span>Q</span></strong><span>{cashier ? "Cashier POS" : "Kitchen display"} · {shopName}</span></div>
      <div className="target-row">
        <span className={"live-indicator " + (available ? "active" : "")}>{available ? "Live" : "Reconnecting"}</span>
        <PrinterPill printing={printing} />
        {!feed.sound && <button className="button secondary" onClick={() => void feed.enableSound()}>Enable sound</button>}
        <button className="button secondary" onClick={() => void act("logout", async () => {
          await issue("/api/pos/auth/logout", "POST"); leave();
        })}>Sign out</button>
      </div>
    </header>
    <main className={"pos-workspace " + (cashier ? "" : "kitchen-workspace")}>
      <section className="pos-panel">
        <div className="section-line"><div><h1>Fulfillment queue</h1><span>{orders.length} active tokens</span></div>
          {!cashier && <kbd>F6 Next ticket</kbd>}
        </div>
        {feed.announcement && <p className="inline-alert green" role="status">{feed.announcement}</p>}
        {notice && <p className="inline-alert amber" role="status">{notice}</p>}
        {!orders.length && <p className="empty-state">{available ? "No paid orders waiting." : "Opening the live queue…"}</p>}
        <div className="ticket-grid">
          {orders.map((order, index) => {
            const next = NEXT[order.status as keyof typeof NEXT];
            const job = printing.job;
            return <article key={order.order_id} className={"ticket status-" + order.status.toLowerCase()}>
              <div className="section-line"><strong className="mono ticket-number">{tokenLabel(order.token_number)}</strong>
                <span className="status-tag">{order.status === "READY" ? "Ready" : order.status === "PREPARING" ? "Preparing" : "Paid"}</span></div>
              <TicketItems items={order.items} />
              {cashier && <p className="mono">{rupees(order.total_paise)} · {order.payment_method === "CASH"
                ? "Cash" : order.payment_method ?? "Payment recorded"}</p>}
              {job.phase === "printing" && job.order.order_id === order.order_id && <p className="printing-label" role="status">
                <i /> Printing Token {tokenLabel(order.token_number)}…
              </p>}
              <div className="target-row">
                {!cashier && next && <button ref={index === 0 ? kitchenButton : undefined} className="button primary"
                  disabled={!available || pending === order.order_id}
                  onClick={() => void act(order.order_id, () => issue("/api/pos/orders/" + order.order_id + "/status", "PATCH",
                    { version: order.version, status: next[0] }))}>{next[1]}</button>}
                <button className="button secondary" onClick={() => void printing.print(order, cashier ? "receipt" : "kitchen")}>
                  {cashier ? "Print receipt" : "Print kitchen ticket"}
                </button>
                {cashier && <button className="button secondary" disabled={!available} onClick={() => setVoidOrder(order)}>Void</button>}
              </div>
            </article>;
          })}
        </div>
      </section>
      {cashier && <aside className="pos-side">
        <section className="pos-panel">
          <div className="section-line"><h2>Cash approvals</h2><kbd>F4</kbd></div>
          {!cash.length && <p className="empty-state">No cash approvals waiting.</p>}
          {cash.map((order, index) => <div className="cash-row target-row" key={order.order_id}>
            <TicketItems items={order.items} />
            <b className="mono">{rupees(order.total_paise)}</b>
            <button ref={index ? undefined : cashButton} className="button primary" disabled={!available || pending !== null}
              onClick={() => void confirmCash(order)}>Approve</button>
            <button className="button secondary" disabled={!available} onClick={() => setVoidOrder(order)}>Void</button>
          </div>)}
        </section>
        <section className="pos-panel">
          <div className="section-line"><h2>Menu stock</h2><kbd>F2</kbd></div>
          <input ref={stock} className="stock-search" value={search} onChange={(event) => setSearch(event.target.value)}
            aria-label="Find a menu item" placeholder="Find an item" />
          {catalog && groupMenu(catalog.items.filter((item) => itemName(item).toLowerCase().includes(search.toLowerCase())), catalog.categories)
            .map((group) => <section key={group.id} className="stock-group" aria-label={group.name}>
              <h3>{group.name}</h3>
              {group.items.map((item) => {
                const update = feed.view?.stockChanges.get(item.item_id);
                const stocked = update && update.catalog_revision > catalog.catalog_revision ? update.in_stock : item.in_stock;
                return <div className="stock-row target-row" key={item.item_id}>
                  <span>{itemName(item)}</span><button className="button secondary stock-toggle" aria-pressed={stocked}
                    disabled={!available || pending === item.item_id} onClick={() => void act(item.item_id, async () => {
                      await issue("/api/pos/menu/" + item.item_id + "/stock", "PATCH", { in_stock: !stocked });
                      await originMenu();
                    })}>{stocked ? "In stock" : "Sold out"}</button>
                </div>;
              })}
            </section>)}
        </section>
        <section className="pos-panel">
          <button className="button secondary" aria-expanded={simulationOpen} onClick={() => setSimulationOpen(!simulationOpen)}>Demo payment</button>
          {simulationOpen && <form className="fields" onSubmit={(event) => {
            event.preventDefault();
            void act("simulate", async () => {
              const outcome = await issue<{ outcome: string }>("/api/pos/demo/orders/" + encodeURIComponent(simulation.trim()) + "/simulate-credit", "POST");
              setNotice(outcome.outcome === "SETTLED" ? "Demo payment confirmed." : "Demo payment: " + outcome.outcome.toLowerCase().replaceAll("_", " "));
            });
          }}>
            <label>Order ID<input value={simulation} onChange={(event) => setSimulation(event.target.value)} required pattern="[a-zA-Z0-9_-]{1,32}" /></label>
            <button className="button primary" disabled={pending !== null || !available}>Simulate Payment</button>
          </form>}
        </section>
      </aside>}
    </main>
    {voidOrder && <Modal title="Void order" onClose={() => setVoidOrder(null)}>
      <p className="mono">{tokenLabel(voidOrder.token_number)} · {rupees(voidOrder.total_paise)}</p>
      <form className="fields" onSubmit={(event) => {
        event.preventDefault();
        const reason = String(new FormData(event.currentTarget).get("reason") ?? "").trim();
        if (!reason) return;
        void act(voidOrder.order_id, async () => {
          await issue("/api/pos/orders/" + voidOrder.order_id + "/void", "POST",
            { version: voidOrder.version, reason }, actionKey("void:" + voidOrder.order_id + ":" + voidOrder.version + ":" + reason));
          setVoidOrder(null);
        });
      }}>
        <label>Reason<input name="reason" required maxLength={160} /></label>
        <button className="button primary" disabled={pending !== null}>Confirm void</button>
      </form>
    </Modal>}
    <PrintOverlays printing={printing} />
  </>;
}

export default function PosPage() {
  const [session, setSession] = useState<Staff | null | undefined>(undefined);
  const [initialSimulation] = useState(() => new URLSearchParams(location.search).get("simulate") ?? "");
  useEffect(() => {
    let open = true;
    void api<Staff>("/api/pos/auth/session").then((value) => { if (open) setSession(value); })
      .catch(() => { if (open) setSession(null); });
    return () => { open = false; };
  }, []);
  return <div className="surface pos">
    <RouteGuard decision={routeGuard("pos", session === undefined ? undefined : session?.role ?? null)} signIn={<PosSignIn onSignIn={(value) => {
      setSession(value);
      navigate("/pos", true);
    }} />}>
      {session && <Workspace key={session.user_id} session={session} leave={() => setSession(null)} initialSimulation={initialSimulation} />}
    </RouteGuard>
  </div>;
}
