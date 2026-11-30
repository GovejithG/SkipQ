import { useCallback, useEffect, useRef, useState } from "react";
import Modal from "../../components/Modal";
import { useFeed } from "../../components/Realtime/useFeed";
import { routeGuard, RouteGuard } from "../../components/RouteGuards/RouteGuards";
import TapFallbackMenu, { itemName } from "../../components/TapFallbackMenu/TapFallbackMenu";
import VoiceMic from "../../components/VoiceMic/VoiceMic";
import type { VoiceLine, VoiceResult } from "../../components/VoiceMic/api";
import { api, ApiError, errorText, issue, rupees, tokenLabel } from "../../lib/api";
import { groupMenu, type Catalog, type MenuItem } from "../../lib/menu";
import Waveform from "./Waveform";
import { isTerminal, liveQr, persistOrder, restoreOrder, type PaymentOrder } from "./recovery";

type CartLine = VoiceLine & { takeaway?: boolean };
const KIOSK_TIMEOUT = 2 * 60_000;
type MenuSnapshot = Pick<Catalog, "items" | "categories"> & { shop_name?: string };

const PHASE: Record<PaymentOrder["status"], string> = {
  DRAFT: "Review your cart", AWAITING_PAYMENT: "Waiting for payment", PAID: "Payment received",
  PREPARING: "Being prepared", READY: "Ready to collect", COMPLETED: "Collected", VOIDED: "Order cancelled",
};

function readMenu(shop: string): MenuSnapshot {
  try {
    const data = JSON.parse(localStorage.getItem("skipq-menu:" + shop) ?? "null");
    if (Array.isArray(data)) return { items: data, categories: [] };
    if (Array.isArray(data?.items) && Array.isArray(data?.categories)) return data;
  } catch { /* A missing or invalid cache can be replaced by the next catalog response. */ }
  return { items: [], categories: [] };
}

function MenuBoard({ items, categories, loading = false }: { items: MenuItem[]; categories: Catalog["categories"]; loading?: boolean }) {
  if (!items.length) return <p>{loading ? "Loading menu…" : "No items to show."}</p>;
  return <div className="customer-menu-groups">
    {groupMenu(items, categories).map((group) => <section key={group.id} aria-label={group.name}>
      <h3>{group.name}</h3>
      <ul>{group.items.map((item) => <li key={item.item_id}>
        <span>{itemName(item)}</span>
        {item.in_stock ? <span className="mono">{rupees(item.unit_price_paise)}</span> :
          <span className="menu-sold-out">Sold out</span>}
      </li>)}</ul>
    </section>)}
  </div>;
}

function getStatus(id: string, refresh = false) {
  return api<PaymentOrder>("/api/order/orders/" + encodeURIComponent(id) + (refresh ? "?refresh_payment=true" : ""));
}

function PickupToken({ order }: { order: PaymentOrder }) {
  const live = useFeed("/ws/order/" + order.order_id);
  const status = live.view?.order?.status ?? order.status;

  return <details className="customer-section">
    <summary className="button secondary">Track token {tokenLabel(order.token_number)} · {PHASE[status]}</summary>
    {live.announcement && <p role="status">{live.announcement}</p>}
    {!live.sound && !isTerminal(status) && <button className="button secondary"
      onClick={() => void live.enableSound()}>Enable ready chime</button>}
  </details>;
}

export default function CustomerPage({ shop }: { shop: string }) {
  const [{ items: menu, categories, shop_name: shopName }, setMenu] = useState(() => readMenu(shop));
  const [session, setSession] = useState<"checking" | "ready" | "expired" | "offline">("checking");
  const [notice, setNotice] = useState("");
  const [fallback, setFallback] = useState("");
  const [tapMenuOpen, setTapMenuOpen] = useState(false);
  const [cart, setCart] = useState<CartLine[]>([]);
  const [voice, setVoice] = useState<VoiceResult | null>(null);
  const [analyser, setAnalyser] = useState<AnalyserNode | null>(null);
  const [quote, setQuote] = useState<PaymentOrder | null>(null);
  const [quoteItems, setQuoteItems] = useState("");
  const [active, setActive] = useState<PaymentOrder | null>(null);
  const [orderingAgain, setOrderingAgain] = useState(false);
  const [previousOrders, setPreviousOrders] = useState<PaymentOrder[]>([]);
  const latestOrder = useRef<PaymentOrder | null>(null);
  const catalogRevision = useRef(-1);
  const menuSection = useRef<HTMLElement>(null);
  const cartSection = useRef<HTMLElement>(null);
  const [showPayment, setShowPayment] = useState(false);
  const [showCashCancel, setShowCashCancel] = useState(false);
  const [busy, setBusy] = useState(false);
  const [now, setNow] = useState(Date.now());
  const [simulationHandoff, setSimulationHandoff] = useState(false);
  const [online, setOnline] = useState(navigator.onLine);
  const checkoutKey = useRef(new Map<string, string>());
  const live = useFeed(active && !isTerminal(active.status) ? "/ws/order/" + active.order_id : null);

  const clearSession = useCallback(() => {
    persistOrder(localStorage, null);
    setSession("expired");
    setOrderingAgain(false);
    setPreviousOrders([]);
    setCart([]);
    setVoice(null);
    setTapMenuOpen(false);
    setFallback("");
    latestOrder.current = null;
    setActive(null);
    setQuote(null);
    setShowPayment(false);
    setShowCashCancel(false);
    setQuoteItems("");
    checkoutKey.current.clear();
  }, []);

  const refreshMenu = useCallback(async () => {
    const catalog = await api<Catalog>("/api/order/menu");
    if (catalog.catalog_revision < catalogRevision.current) return;
    catalogRevision.current = catalog.catalog_revision;
    const snapshot = { items: catalog.items, categories: catalog.categories, shop_name: catalog.shop_name };
    setMenu(snapshot);
    try { localStorage.setItem("skipq-menu:" + shop, JSON.stringify(snapshot)); } catch {}
  }, [shop]);

  const acceptOrder = useCallback((order: PaymentOrder) => {
    const current = latestOrder.current;
    if (order.shop_id !== shop || (current && current.order_id === order.order_id && current.version > order.version)) return;
    if (current?.order_id !== order.order_id) {
      if (current?.token_number != null && !isTerminal(current.status)) {
        setPreviousOrders((orders) => [...orders, current]);
      }
      setOrderingAgain(false);
    }
    latestOrder.current = order;
    setActive(order);
    persistOrder(localStorage, isTerminal(order.status) ? null : { shop_id: shop, order_id: order.order_id });
    if (order.status !== "AWAITING_PAYMENT") setShowPayment(false);
    if (order.status !== "AWAITING_PAYMENT") setShowCashCancel(false);
  }, [shop]);

  function openTapMenu(message: string) {
    setTapMenuOpen(true);
    setFallback(message);
    if (!document.hidden) menuSection.current?.focus();
  }

  useEffect(() => {
    let activeEffect = true;
    const claims = new URLSearchParams(location.search);
    const sig = claims.get("sig");
    const expiry = claims.get("exp");
    async function open() {
      const entry = sig && expiry && /^\d+$/.test(expiry)
        ? await issue<{ shop_id: string }>("/api/order/session", "POST", { shop_id: shop, sig, exp: Number(expiry) })
        : await api<{ shop_id: string }>("/api/order/session");
      if (!activeEffect) return;
      if (entry.shop_id !== shop) {
        clearSession();
        return;
      }
      if (sig || expiry) history.replaceState(null, "", location.pathname);
      setSession("ready");
      try {
        const saved = await restoreOrder(localStorage, shop, getStatus);
        if (saved && activeEffect) {
          acceptOrder(saved);
          setShowPayment(saved.status === "AWAITING_PAYMENT" && saved.payment_method === "UPI");
        }
      } catch (error) {
        if (!activeEffect) return;
        if (error instanceof ApiError && error.status === 401) clearSession();
        else setNotice(error instanceof ApiError && error.status === 404
          ? "That order is no longer available. You can start a new one."
          : "Couldn’t restore the order yet. Reconnect and reload to check its status.");
      }
      if (activeEffect) await refreshMenu().catch(() => {
        setTapMenuOpen(true);
        setFallback("Showing the last saved menu.");
      });
    }
    void open().catch((error: unknown) => {
      if (!activeEffect) return;
      if (error instanceof ApiError && [401, 403, 404, 422].includes(error.status)) clearSession();
      else setSession("offline");
    });
    return () => { activeEffect = false; };
  }, [shop, acceptOrder, clearSession, refreshMenu]);

  useEffect(() => {
    const offline = () => {
      setOnline(false);
      setTapMenuOpen(true);
      setFallback("You’re offline. You can browse the saved menu.");
    };
    const reconnect = () => {
      setOnline(true);
      setFallback("");
      if (session === "ready") void refreshMenu().catch(() => {});
    };
    window.addEventListener("offline", offline);
    window.addEventListener("online", reconnect);
    return () => {
      window.removeEventListener("offline", offline);
      window.removeEventListener("online", reconnect);
    };
  }, [session, refreshMenu]);

  useEffect(() => {
    if (!online || session !== "ready" || (active && !orderingAgain)) return;
    const checkStock = () => {
      if (!document.hidden) void refreshMenu().catch(() => {});
    };
    const timer = window.setInterval(checkStock, 5000);
    document.addEventListener("visibilitychange", checkStock);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", checkStock);
    };
  }, [online, session, active, orderingAgain, refreshMenu]);

  useEffect(() => {
    if (voice && !voice.low_confidence) cartSection.current?.focus();
  }, [voice]);

  useEffect(() => {
    if (session !== "ready") return;
    let timer: number;
    const reset = () => {
      window.clearTimeout(timer);
      timer = window.setTimeout(() => {
        // On handset return, let the API check the original session first.
        if (document.hidden) return;
        clearSession();
        void issue("/api/order/session", "DELETE").catch(() => {});
      }, KIOSK_TIMEOUT);
    };
    reset();
    window.addEventListener("pointerdown", reset);
    window.addEventListener("keydown", reset);
    document.addEventListener("visibilitychange", reset);
    return () => {
      window.clearTimeout(timer);
      window.removeEventListener("pointerdown", reset);
      window.removeEventListener("keydown", reset);
      document.removeEventListener("visibilitychange", reset);
    };
  }, [session, clearSession]);

  const incoming = live.view?.order;
  const currentId = active?.order_id;
  useEffect(() => {
    const current = latestOrder.current;
    if (!current || !incoming || incoming.order_id !== current.order_id) return;
    acceptOrder({ ...current, ...incoming, qr: incoming.status === "AWAITING_PAYMENT"
      ? ("qr" in incoming ? (incoming as PaymentOrder).qr : current.qr) : null });
  }, [incoming, acceptOrder]);

  useEffect(() => {
    if (!currentId || !online || isTerminal(active.status)) return;
    let stopped = false;
    let requesting = false;
    const request = async () => {
      if (requesting || document.hidden) return;
      requesting = true;
      try {
        const result = await getStatus(currentId, active.status === "AWAITING_PAYMENT" && active.payment_method === "UPI");
        if (!stopped && latestOrder.current?.order_id === currentId) acceptOrder(result);
      } catch (error) {
        if (!stopped && error instanceof ApiError && [401, 403, 404].includes(error.status)) clearSession();
      } finally { requesting = false; }
    };
    const clock = window.setInterval(() => setNow(Date.now()), 1000);
    const poll = window.setInterval(() => {
      if (active.status === "AWAITING_PAYMENT" || live.connection !== "live") void request();
    }, 5000);
    window.addEventListener("pageshow", request);
    window.addEventListener("focus", request);
    document.addEventListener("visibilitychange", request);
    return () => {
      stopped = true;
      window.clearInterval(clock);
      window.clearInterval(poll);
      window.removeEventListener("pageshow", request);
      window.removeEventListener("focus", request);
      document.removeEventListener("visibilitychange", request);
    };
  }, [currentId, active?.status, active?.payment_method, online, live.connection, acceptOrder, clearSession]);

  const select = (id: string) => setCart((items) => {
    const index = items.findIndex((line) => line.item_id === id && !line.modifiers.length && !line.takeaway);
    if (index < 0) return [...items, { item_id: id, quantity: 1, modifiers: [] }];
    return items.map((item, at) => at === index ? { ...item, quantity: Math.min(100, item.quantity + 1) } : item);
  });

  function record(result: VoiceResult) {
    if (!result.items.length) return;
    setVoice(result);
    setCart(result.items);
    setTapMenuOpen(result.low_confidence);
    setFallback(result.low_confidence ? "Check the highlighted suggestions or tap a replacement." : "");
  }

  async function review() {
    setBusy(true);
    setNotice("");
    try {
      const saved = await issue<PaymentOrder>(quote ? "/api/order/orders/" + quote.order_id : "/api/order/orders",
        quote ? "PATCH" : "POST", {
          items: cart, ...(voice ? { voice_request_id: voice.voice_request_id } : {}),
          ...(quote ? { version: quote.version } : {}),
        });
      setQuote(saved);
      setQuoteItems(JSON.stringify(cart));
    } catch (error) {
      if (error instanceof ApiError && error.status === 401) clearSession();
      else setNotice(errorText(error));
    } finally { setBusy(false); }
  }

  async function checkout(method: "UPI" | "CASH") {
    if (!quote || quoteItems !== JSON.stringify(cart)) return;
    const signature = [quote.order_id, quote.version, method].join(":");
    const key = checkoutKey.current.get(signature) ?? crypto.randomUUID();
    checkoutKey.current.set(signature, key);
    setBusy(true);
    setNotice("");
    persistOrder(localStorage, { shop_id: shop, order_id: quote.order_id });
    void live.enableSound();
    try {
      const started = await issue<PaymentOrder>("/api/order/orders/" + quote.order_id + "/checkout",
        "POST", { method, version: quote.version }, key);
      acceptOrder(started);
      setShowPayment(method === "UPI" && started.status === "AWAITING_PAYMENT");
    } catch (error) {
      if (error instanceof ApiError && error.status === 401) clearSession();
      else {
        setNotice(errorText(error));
        try {
          const current = await getStatus(quote.order_id);
          if (current.status === "DRAFT") {
            persistOrder(localStorage, null);
            setQuote(current);
            if (error instanceof ApiError && error.status === 409) setQuoteItems("");
          } else {
            acceptOrder(current);
            setShowPayment(current.status === "AWAITING_PAYMENT" && current.payment_method === "UPI");
          }
        } catch { /* Keep the order pointer for recovery on a network error. */ }
      }
    } finally { setBusy(false); }
  }

  async function cancelCash(order: PaymentOrder) {
    const signature = "cancel-cash:" + order.order_id;
    const key = checkoutKey.current.get(signature) ?? crypto.randomUUID();
    checkoutKey.current.set(signature, key);
    setBusy(true);
    setNotice("");
    try {
      const cancelled = await issue<PaymentOrder>("/api/order/orders/" + order.order_id + "/cancel-cash",
        "POST", { version: order.version }, key);
      acceptOrder(cancelled);
    } catch (error) {
      if (error instanceof ApiError && error.status === 401) clearSession();
      else {
        setNotice(errorText(error));
        if (error instanceof ApiError && error.status === 409) {
          await getStatus(order.order_id).then(acceptOrder).catch(() => {});
        }
      }
    } finally {
      setShowCashCancel(false);
      setBusy(false);
    }
  }

  async function simulate() {
    if (!active) return;
    try {
      const staff = await api<{ role: string; shop_id: string }>("/api/pos/auth/session");
      if (staff.role !== "CASHIER" || staff.shop_id !== shop) { setSimulationHandoff(true); return; }
      await issue("/api/pos/demo/orders/" + active.order_id + "/simulate-credit", "POST");
      acceptOrder(await getStatus(active.order_id));
    } catch (error) {
      if (error instanceof ApiError && (error.status === 401 || error.status === 403)) setSimulationHandoff(true);
      else setNotice(errorText(error));
    }
  }

  const count = cart.reduce((total, line) => total + line.quantity, 0);
  const quoteReady = quote && quoteItems === JSON.stringify(cart);
  const qr = active ? liveQr(active, Math.max(now, Date.now())) : null;
  const awaitingCash = active?.status === "AWAITING_PAYMENT" && active.payment_method === "CASH";
  const showTapMenu = tapMenuOpen || !online || session === "offline";
  return (
    <RouteGuard decision={routeGuard("order", null)}>
      <main className="surface customer">
        <div className="customer-shell">
          <header className="customer-brand"><strong>Skip<span>Q</span></strong><span>{shopName ?? shop}</span></header>
          {session === "checking" && <p role="status" className="hint">Opening the shop menu…</p>}
          {session === "expired" && <div className="inline-alert amber" role="status">
            Your session ended. Scan the shop’s order QR to start again.
          </div>}
          {session === "offline" && <div className="inline-alert amber" role="status">
            The shop is unreachable. You can browse the saved menu, then reload to reconnect.
          </div>}
          {previousOrders.map((order) => <PickupToken key={order.order_id} order={order} />)}
          {active && orderingAgain && <div className="customer-section">
            <button className="button secondary" onClick={() => setOrderingAgain(false)}>
              Track token {tokenLabel(active.token_number)} · {PHASE[active.status]}
            </button>
            {live.announcement && <p role="status">{live.announcement}</p>}
            {!live.sound && !isTerminal(active.status) && <button className="button secondary"
              onClick={() => void live.enableSound()}>Enable ready chime</button>}
          </div>}
          {active && !orderingAgain ? (
            <>
              <section className={"thermal customer-slip state-" + active.status.toLowerCase()} aria-label="Live token">
                <p>Your token</p>
                <strong className="mono slip-number">{tokenLabel(active.token_number)}</strong>
                <h1>{awaitingCash ? "Waiting for cash approval" : PHASE[active.status]}</h1>
                <p className="mono">{rupees(active.total_paise)}</p>
                {active.status === "AWAITING_PAYMENT" && <p>
                  {active.payment_method === "CASH" ? "Pay the cashier at this shop. Your token appears once they confirm payment."
                    : active.payment_verification === "CREDIT_REPORTED" ? "Payment reported. Waiting for confirmation."
                    : "Complete the UPI payment to receive a token."}
                </p>}
                {active.void_reason === "QR_EXPIRED" && <p>The UPI QR expired. Start a new order to pay.</p>}
                {live.announcement && <p role="status">{live.announcement}</p>}
              </section>
              {active.status === "AWAITING_PAYMENT" && active.payment_method === "UPI" &&
                <button className="button primary" onClick={() => setShowPayment(true)}>View UPI payment</button>}
              {awaitingCash && <>
                <button className="button secondary" disabled={busy || !online || session !== "ready"}
                  onClick={() => setShowCashCancel(true)}>Cancel cash request</button>
                <details className="customer-section" onToggle={(event) => {
                  if (event.currentTarget.open && online) void refreshMenu().catch(() => {});
                }}>
                  <summary className="button secondary">View menu</summary>
                  <MenuBoard items={menu} categories={categories} />
                </details>
              </>}
              {!live.sound && !isTerminal(active.status) && <button className="button secondary" onClick={() => void live.enableSound()}>Enable ready chime</button>}
              {(isTerminal(active.status) || active.token_number != null) &&
                <button className="button primary" onClick={() => {
                  const terminal = isTerminal(active.status);
                  if (terminal) {
                    latestOrder.current = null;
                    setActive(null);
                  }
                  setOrderingAgain(!terminal);
                  setQuote(null); setQuoteItems(""); setCart([]); setVoice(null); setNotice(""); setShowPayment(false);
                  setTapMenuOpen(false); setFallback("");
                }}>Start another order</button>}
              {live.connection === "reconnecting" && <p role="status">Reconnecting to the counter…</p>}
            </>
          ) : (
            <>
              <h1 className="customer-title">What are you <em>having?</em></h1>
              {!quoteReady && online && session === "ready" && <div className="customer-voice">
                <VoiceMic onResult={record} onFallback={openTapMenu} onAnalyser={setAnalyser}
                  buttonClassName="button primary mic-button" decoration={<span className="mic-icon" aria-hidden="true">
                    <Waveform analyser={analyser} />
                    <span className="microphone-glyph" />
                  </span>} />
              </div>}
              <section className="customer-section" ref={menuSection} tabIndex={-1} aria-labelledby="customer-menu-heading">
                <div className="section-line">
                  <h2 id="customer-menu-heading">Menu</h2>
                  {session === "ready" && online && <button type="button" className="button menu-mode"
                    aria-expanded={showTapMenu} aria-controls="customer-menu-items" onClick={() => {
                      setTapMenuOpen(!showTapMenu);
                      setFallback("");
                    }}>{showTapMenu ? "View menu" : "Order by tapping"}</button>}
                </div>
                <div id="customer-menu-items">
                  {showTapMenu ? <TapFallbackMenu items={menu} message={fallback} onSelect={select} /> :
                    <MenuBoard items={menu} categories={categories} loading={session === "checking"} />}
                </div>
              </section>
              {cart.length > 0 && <section className="customer-section" ref={cartSection} tabIndex={-1} aria-label="Your order">
                <div className="section-line"><h2>Your order</h2><span>{count} items</span></div>
                {voice?.low_confidence && <p className="inline-alert amber" role="status">Some suggestions need a quick check.</p>}
                {cart.map((line, index) => {
                  const item = menu.find((entry) => entry.item_id === line.item_id);
                  return <div key={line.item_id + ":" + index} className={"cart-line " + (voice?.low_confidence ? "cart-uncertain" : "")}>
                    <div><strong>{item ? itemName(item) : "Unavailable item"}</strong>
                      <p className="mono">{item && rupees(item.unit_price_paise)}</p></div>
                    <div className="target-row">
                      <button className="button secondary" aria-label="Remove one" onClick={() => setCart((list) => list.flatMap((value, at) =>
                        at !== index ? [value] : value.quantity > 1 ? [{ ...value, quantity: value.quantity - 1 }] : []))}>−</button>
                      <b className="mono">{line.quantity}</b>
                      <button className="button secondary" aria-label="Add one" onClick={() => setCart((list) => list.map((value, at) =>
                        at === index ? { ...value, quantity: Math.min(100, value.quantity + 1) } : value))}>+</button>
                    </div>
                    {voice?.low_confidence && <div className="target-row quick-fixes">
                      {menu.filter((entry) => entry.in_stock && entry.item_id !== line.item_id).slice(0, 3).map((entry) =>
                        <button key={entry.item_id} className="button secondary" onClick={() => setCart((list) => list.map((value, at) =>
                          at === index ? { ...value, item_id: entry.item_id, modifiers: [] } : value))}>{itemName(entry)}</button>)}
                    </div>}
                  </div>;
                })}
                {session === "ready" && <div className="target-row cart-pay">
                  {quoteReady ? <>
                    <div><span>Total</span><strong className="mono">{rupees(quote.total_paise)}</strong></div>
                    <button className="button primary" disabled={busy || !online} onClick={() => void checkout("UPI")}>Pay by UPI</button>
                    <button className="button secondary" disabled={busy || !online} onClick={() => void checkout("CASH")}>Pay cash</button>
                  </> : <button className="button primary" disabled={busy || !online} onClick={() => void review()}>Review total</button>}
                </div>}
              </section>}
            </>
          )}
          {notice && <p className="inline-alert amber" role="status">{notice}</p>}
        </div>
        {showCashCancel && awaitingCash && active && <Modal title="Cancel cash request?" onClose={() => setShowCashCancel(false)}>
          <p>Only cancel if you haven’t handed cash to the cashier.</p>
          <button className="button primary" disabled={busy || !online}
            onClick={() => void cancelCash(active)}>Confirm cancellation</button>
          <button className="button secondary" disabled={busy} onClick={() => setShowCashCancel(false)}>Keep order</button>
        </Modal>}
        {showPayment && active && <Modal title="Scan to pay" className="payment-dialog" onClose={() => setShowPayment(false)}>
          <p className="mono payment-amount">{rupees(active.total_paise)}</p>
          {qr ? <>
            <img src={qr.display_url} className="payment-qr" alt="UPI checkout QR code" />
            <p>Expires at <time className="mono">{new Date(qr.expires_at).toLocaleTimeString("en-IN")}</time></p>
            {qr.provider === "mock" && <button className="button primary" onClick={() => void simulate()}>Simulate Payment</button>}
            {qr.provider === "mock" && simulationHandoff && <p>Ask a Cashier to confirm this demo payment.
              <a className="button secondary" href={"/pos?simulate=" + active.order_id} target="_blank" rel="noreferrer">Open Cashier POS</a>
            </p>}
            {qr.provider === "razorpay" && <p>Open GPay or PhonePe and scan the QR.</p>}
          </> : <p role="status">{active.qr ? "This QR has expired. Checking its final status…" : "Waiting for the payment QR…"}</p>}
          <button className="button secondary" onClick={() => setShowPayment(false)}>Back to token status</button>
        </Modal>}
      </main>
    </RouteGuard>
  );
}
