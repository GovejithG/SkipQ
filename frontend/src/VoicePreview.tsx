import { useEffect, useRef, useState } from "react";
import TapFallbackMenu, { itemName, type TapItem } from "./components/TapFallbackMenu/TapFallbackMenu";
import VoiceMic from "./components/VoiceMic/VoiceMic";
import type { VoiceLine, VoiceResult } from "./components/VoiceMic/api";

type Draft = { order_id: string; version: number; total_paise: number; status: "DRAFT" | "AWAITING_PAYMENT" };

const jsonHeaders = { "Content-Type": "application/json", "X-SkipQ-CSRF": "1" };

async function orderApi(path: string, init: RequestInit = {}) {
  const response = await fetch(path, { ...init, credentials: "include" });
  if (!response.ok) throw new Error("The server could not complete that request.");
  return response.json();
}

function readMenu(key: string): TapItem[] {
  try {
    const items = JSON.parse(localStorage.getItem(key) ?? "[]");
    return Array.isArray(items) ? items : [];
  } catch {
    return [];
  }
}

export default function VoicePreview({ shop }: { shop: string }) {
  const cacheKey = "skipq-menu:" + shop;
  const [menu, setMenu] = useState<TapItem[]>(() => readMenu(cacheKey));
  const [sessionReady, setSessionReady] = useState(false);
  const [notice, setNotice] = useState("Checking the customer session…");
  const [fallback, setFallback] = useState("");
  const [result, setResult] = useState<VoiceResult | null>(null);
  const [items, setItems] = useState<VoiceLine[]>([]);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [savedItems, setSavedItems] = useState("");
  const [saving, setSaving] = useState(false);
  const cashKey = useRef<string | null>(null);
  const editable = draft?.status !== "AWAITING_PAYMENT";

  useEffect(() => {
    const cancel = new AbortController();
    const params = new URLSearchParams(location.search);
    const sig = params.get("sig");
    const exp = params.get("exp");

    async function prepare() {
      const session = sig && exp
        ? await orderApi("/api/order/session", {
          method: "POST", headers: jsonHeaders, signal: cancel.signal,
          body: JSON.stringify({ shop_id: shop, sig, exp: Number(exp) }),
        })
        : await orderApi("/api/order/session", { signal: cancel.signal });
      if (session.shop_id !== shop || cancel.signal.aborted) throw new Error("Wrong shop");
      if (sig && exp) history.replaceState(null, "", location.pathname);
      setSessionReady(true);
      setNotice("");
      const catalog = await orderApi("/api/order/menu", { signal: cancel.signal });
      if (cancel.signal.aborted) return;
      setMenu(catalog.items);
      try {
        localStorage.setItem(cacheKey, JSON.stringify(catalog.items));
      } catch {
        // Ordering still works when browser storage is unavailable.
      }
    }

    void prepare().catch(() => {
      if (!cancel.signal.aborted) {
        setNotice("Open a signed link for this shop. A saved menu is available offline if you’ve visited before.");
        setFallback("Choose from the saved menu.");
      }
    });
    return () => cancel.abort();
  }, [shop, cacheKey]);

  function choose(itemId: string) {
    if (!editable) return;
    setItems((current) => {
      const index = current.findIndex((line) => line.item_id === itemId && !line.modifiers.length);
      if (index < 0) return [...current, { item_id: itemId, quantity: 1, modifiers: [] }];
      return current.map((line, position) => position === index
        ? { ...line, quantity: Math.min(100, line.quantity + 1) } : line);
    });
  }

  function suggested(extraction: VoiceResult) {
    if (!extraction.items.length) return;
    setResult(extraction);
    setItems(extraction.items);
    setFallback("");
  }

  async function save() {
    setSaving(true);
    try {
      const saved: Draft = await orderApi("/api/order/orders" + (draft ? "/" + draft.order_id : ""), {
        method: draft ? "PATCH" : "POST", headers: jsonHeaders,
        body: JSON.stringify({
          items, ...(result ? { voice_request_id: result.voice_request_id } : {}),
          ...(draft ? { version: draft.version } : {}),
        }),
      });
      setDraft(saved);
      setSavedItems(JSON.stringify(items));
      cashKey.current = null;
      setNotice("Draft saved · " + (saved.total_paise / 100)
        .toLocaleString("en-IN", { style: "currency", currency: "INR" }));
    } catch {
      setNotice("Could not save the draft. Check availability and your connection, then try again.");
    } finally {
      setSaving(false);
    }
  }

  async function submitCash() {
    if (!draft || JSON.stringify(items) !== savedItems || !editable) return;
    setSaving(true);
    try {
      cashKey.current ??= crypto.randomUUID();
      setDraft(await orderApi("/api/order/orders/" + draft.order_id + "/checkout", {
        method: "POST", headers: { ...jsonHeaders, "Idempotency-Key": cashKey.current },
        body: JSON.stringify({ method: "CASH", version: draft.version }),
      }));
      setNotice("Waiting for Cashier cash approval.");
      setFallback("");
    } catch {
      setNotice("Couldn’t submit the saved draft. Refresh its quote and try again.");
    } finally {
      setSaving(false);
    }
  }

  return (
    <main className="mx-auto min-h-screen max-w-xl space-y-6 px-5 py-8 text-slate-950">
      <h1 className="text-2xl font-semibold">SkipQ voice preview</h1>
      {sessionReady && editable && <VoiceMic onResult={suggested} onFallback={setFallback} />}
      {sessionReady && editable && !fallback && (
        <button type="button" className="min-h-11 underline" onClick={() => setFallback("Choose items from the menu.")}>
          Use tap menu
        </button>
      )}
      {fallback && editable && <TapFallbackMenu items={menu} message={fallback} onSelect={choose} />}
      {items.length > 0 && (
        <section className={result?.low_confidence ? "space-y-3 rounded-xl bg-amber-50 p-4" : "space-y-3"}>
          <h2 className="text-lg font-semibold">Review items</h2>
          {result?.low_confidence && (
            <p role="status">Some items may be incorrect.
              <button type="button" className="ml-2 min-h-11 underline" onClick={() => setFallback("Choose the items you meant.")}>
                Correct using the tap menu
              </button>
            </p>
          )}
          <ul className="divide-y">
            {items.map((line, index) => {
              const item = menu.find(({ item_id }) => item_id === line.item_id);
              const name = item ? itemName(item) : "Unavailable item";
              return (
                <li key={line.item_id + ":" + index} className="flex min-h-12 items-center justify-between gap-2">
                  <span>{name} {line.modifiers.length > 0 && "· " + line.modifiers.join(", ")}</span>
                  <div className="flex items-center gap-2">
                    <button type="button" aria-label={"Remove one " + name} className="min-h-11 min-w-11" disabled={!editable || saving}
                      onClick={() => setItems((current) => current.flatMap((value, at) =>
                        at !== index ? [value] : value.quantity > 1 ? [{ ...value, quantity: value.quantity - 1 }] : []
                      ))}
                    >−</button>
                    <span>{line.quantity}</span>
                    <button type="button" aria-label={"Add one " + name} className="min-h-11 min-w-11" disabled={!editable || saving}
                      onClick={() => setItems((current) => current.map((value, at) =>
                        at === index ? { ...value, quantity: Math.min(100, value.quantity + 1) } : value
                      ))}
                    >+</button>
                  </div>
                </li>
              );
            })}
          </ul>
          {sessionReady && editable && <button type="button" disabled={saving} onClick={() => void save()}
            className="min-h-11 rounded-lg border border-slate-900 px-4 font-semibold">
            {saving ? "Saving…" : "Save draft"}
          </button>}
          {sessionReady && editable && draft && JSON.stringify(items) === savedItems && (
            <button type="button" disabled={saving} onClick={() => void submitCash()}
              className="ml-2 min-h-11 rounded-lg bg-slate-900 px-4 font-semibold text-white">
              Send for cash approval
            </button>
          )}
        </section>
      )}
      {notice && <p role="status">{notice}</p>}
      {draft && <a className="inline-block min-h-11 underline" href={"/realtime-preview/order/" + draft.order_id}>
        Open live token status
      </a>}
    </main>
  );
}
