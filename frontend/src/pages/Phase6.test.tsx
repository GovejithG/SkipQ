// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { formatEscPos } from "../components/Realtime/receipt";
import { RouteGuard, routeGuard } from "../components/RouteGuards/RouteGuards";
import { ApiError, tokenLabel } from "../lib/api";
import { usePath } from "../lib/navigation";
import AdminPage from "./Admin/AdminPage";
import { StaffPanel } from "./Admin/CatalogStaff";
import { endOwner } from "./Admin/session";
import { ACTIVE_ORDER_KEY, liveQr, persistOrder, restoreOrder, type PaymentOrder } from "./Order/recovery";
import PosPage from "./Pos/PosPage";
import { PrinterPill, PrintOverlays, usePrintFeedback } from "./Pos/printing";

const order: PaymentOrder = {
  shop_id: "shop_a", order_id: "order_a", status: "PAID", version: 2,
  currency: "INR", total_paise: 6500, token_number: 42, token_date: "2026-11-29",
  payment_method: "UPI",
};
const profile = { service: "1234", characteristic: "5678" };
let node: HTMLDivElement;
let root: Root;

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  localStorage.clear();
  history.replaceState(null, "", "/");
  node = document.createElement("div");
  document.body.append(node);
  root = createRoot(node);
});

afterEach(() => {
  act(() => root.unmount());
  endOwner();
  node.remove();
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

function button(label: string) {
  const result = [...node.querySelectorAll("button")].find((item) => item.textContent === label);
  if (!result) throw new Error("Missing button " + label);
  return result;
}

async function click(label: string) {
  await act(async () => button(label).click());
}

function PrinterDemo({ connect, onQueueAction }: {
  connect: Parameters<typeof usePrintFeedback>[0];
  onQueueAction: () => void;
}) {
  const printing = usePrintFeedback(connect);
  return <>
    <PrinterPill printing={printing} />
    <button onClick={() => void printing.print(order)}>Print</button>
    <button onClick={onQueueAction}>Advance queue</button>
    {printing.job.phase === "printing" && <span role="status">Printing Token {tokenLabel(order.token_number)}…</span>}
    <PrintOverlays printing={printing} />
  </>;
}

describe("role guards", () => {
  it("keeps customer entry login-free and enforces staff boundaries", () => {
    expect(routeGuard("order", null)).toEqual({ state: "allowed" });
    expect(routeGuard("admin", "OWNER")).toEqual({ state: "allowed" });
    for (const role of ["CASHIER", "KITCHEN"] as const) {
      expect(routeGuard("admin", role)).toEqual({ state: "denied" });
      expect(routeGuard("pos", role)).toEqual({ state: "allowed" });
    }
    expect(routeGuard("pos", "OWNER")).toEqual({ state: "denied" });
    expect(routeGuard("pos", "CUSTOMER")).toEqual({ state: "denied" });
    expect(routeGuard("admin", undefined)).toEqual({ state: "loading" });
  });

  it("redirects unauthenticated sessions and withholds protected content", async () => {
    for (const surface of ["admin", "pos"] as const) {
      history.replaceState(null, "", "/" + surface + "/protected");
      await act(async () => root.render(<RouteGuard key={surface} decision={routeGuard(surface, null)}
        signIn={<h1>Sign in</h1>}><h1>Protected content</h1></RouteGuard>));
      expect(location.pathname).toBe("/" + surface + "/login");
      expect(node.textContent).toBe("Sign in");
    }
  });
});

describe("Owner shop registration", () => {
  it("switches between sign-in and registration, then opens the dashboard with the new shop ID", async () => {
    const request = vi.fn(async (path: string, _init?: RequestInit) => {
      if (path.endsWith("/refresh")) return Response.json({ message: "Session ended" }, { status: 401 });
      if (path.endsWith("/register")) return Response.json({
        access_token: "test-token", role: "OWNER", shop_id: "anu-tea-shop",
      }, { status: 201 });
      return Response.json({}, { status: 404 });
    });
    vi.stubGlobal("fetch", request);
    function OwnerRoute() { return <AdminPage path={usePath()} />; }
    history.replaceState(null, "", "/admin/staff");
    await act(async () => root.render(<OwnerRoute />));
    expect(node.querySelector("h1")?.textContent).toBe("Owner sign-in");
    await click("New to SkipQ? Register your shop");
    expect(node.querySelector("h1")?.textContent).toBe("Register a new shop");
    expect(node.querySelector<HTMLInputElement>('[name="seed_sample_menu"]')?.checked).toBe(true);
    await click("Already have a shop? Sign in");
    expect(node.querySelector('input[name="shop_id"]')).not.toBeNull();
    await click("New to SkipQ? Register your shop");
    const fields = { shop_name: "Anu Tea Shop", owner_name: "Anu Rao", email_or_phone: "anu@example.test", password: "Example password 42!" };
    for (const [name, value] of Object.entries(fields)) {
      node.querySelector<HTMLInputElement>('input[name="' + name + '"]')!.value = value;
    }
    await act(async () => node.querySelector("form")!.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true })));
    const call = request.mock.calls.find(([path]) => path.endsWith("/register"));
    expect(call?.[1]?.body).toBe(JSON.stringify({ ...fields, seed_sample_menu: true }));
    expect(location.pathname).toBe("/admin");
    expect(node.querySelector("h1")?.textContent).toBe("Overview");
    expect(node.querySelector(".admin-heading")?.textContent).toContain("Shop ID anu-tea-shop");
  });
});

describe("POS sign-in pairing", () => {
  const unauthenticated = () => Response.json({ message: "Invalid credentials" }, { status: 401 });
  const shop = { shop_id: "tea-counter", shop_name: "Tea Counter" };

  async function submit(fields: Record<string, string>) {
    const form = node.querySelector("form")!;
    for (const [name, value] of Object.entries(fields)) {
      form.querySelector<HTMLInputElement>('input[name="' + name + '"]')!.value = value;
    }
    await act(async () => form.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true })));
  }

  it("binds sign-in to the verified shop and lets staff open and cancel re-pairing", async () => {
    const request = vi.fn(async (path: string, _init?: RequestInit) =>
      path.endsWith("/device") ? Response.json(shop) : unauthenticated());
    vi.stubGlobal("fetch", request);
    await act(async () => root.render(<PosPage />));
    expect(node.textContent).toContain("Paired to Tea Counter");
    expect(node.querySelector('[name="shop_id"]')).toBeNull();
    const pin = node.querySelector<HTMLInputElement>('[name="pin"]')!;
    expect(pin.type).toBe("password");
    await click("Show PIN");
    expect(pin.type).toBe("text");
    await click("Hide PIN");
    expect(pin.type).toBe("password");
    await submit({ staff_id: "staff-a", pin: "1234" });
    const login = request.mock.calls.find(([path]) => path.endsWith("/login"));
    expect(JSON.parse(String(login?.[1]?.body))).toEqual({ staff_id: "staff-a", pin: "1234", shop_id: shop.shop_id });
    await click("Switch device");
    expect(node.querySelector('[name="shop_id"]')).toBeNull();
    expect(node.querySelector('[name="enrollment_code"]')).not.toBeNull();
    await click("Back to sign-in");
    expect(node.textContent).toContain("Paired to Tea Counter");
    expect(node.querySelector('[name="shop_id"]')).toBeNull();
  });

  it("shows Owner setup help when unpaired and binds the shop after pairing", async () => {
    let paired = false;
    const request = vi.fn(async (path: string, _init?: RequestInit) => {
      if (path.endsWith("/pair")) { paired = true; return Response.json({ shop_id: shop.shop_id }); }
      if (paired && path.endsWith("/device")) return Response.json(shop);
      return unauthenticated();
    });
    vi.stubGlobal("fetch", request);
    await act(async () => root.render(<PosPage />));
    expect(node.textContent).toContain("Need a Staff ID or device code? Create it in Owner /admin -> Staff & devices.");
    expect(node.querySelector('[name="staff_id"]')).toBeNull();
    await click("Pair a new device");
    await submit({ enrollment_code: " owner-enrollment-code " });
    const pairing = request.mock.calls.find(([path]) => path.endsWith("/pair"));
    expect(JSON.parse(String(pairing?.[1]?.body))).toEqual({ enrollment_code: "owner-enrollment-code" });
    expect(node.textContent).toContain("Paired to Tea Counter");
    expect(node.querySelector('[name="shop_id"]')).toBeNull();
    expect(node.querySelector('[name="staff_id"]')).not.toBeNull();
  });
});

it("lets an Owner reveal only the PIN they are entering", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => Response.json([{ id: "staff-a", role: "CASHIER", enabled: true }])));
  await act(async () => root.render(<StaffPanel />));
  await click("Reset PIN");
  const pin = node.querySelector<HTMLInputElement>('[name="pin"]')!;
  expect(pin.value).toBe("");
  expect(pin.type).toBe("password");
  pin.value = "1234";
  await click("Show PIN");
  expect(pin.type).toBe("text");
  expect(pin.value).toBe("1234");
  await click("Hide PIN");
  expect(pin.type).toBe("password");
});

describe("UPI app-switch recovery", () => {
  it("restores the live server state using only the stored shop and order IDs", async () => {
    persistOrder(localStorage, order);
    expect(JSON.parse(localStorage.getItem(ACTIVE_ORDER_KEY)!)).toEqual({ shop_id: "shop_a", order_id: "order_a" });
    const fetchOrder = vi.fn().mockResolvedValue({ ...order, status: "READY" });
    await expect(restoreOrder(localStorage, order.shop_id, fetchOrder)).resolves.toMatchObject({ status: "READY" });
    expect(fetchOrder).toHaveBeenCalledWith(order.order_id);
  });

  it("clears cross-shop, rejected and completed orders", async () => {
    persistOrder(localStorage, order);
    const fetchOrder = vi.fn();
    await expect(restoreOrder(localStorage, "shop_b", fetchOrder)).resolves.toBeNull();
    expect(fetchOrder).not.toHaveBeenCalled();
    expect(localStorage.getItem(ACTIVE_ORDER_KEY)).toBeNull();

    persistOrder(localStorage, order);
    fetchOrder.mockRejectedValueOnce(new ApiError(401, "Session ended"));
    await expect(restoreOrder(localStorage, order.shop_id, fetchOrder)).rejects.toMatchObject({ status: 401 });
    expect(localStorage.getItem(ACTIVE_ORDER_KEY)).toBeNull();

    persistOrder(localStorage, order);
    fetchOrder.mockResolvedValueOnce({ ...order, status: "COMPLETED" });
    await expect(restoreOrder(localStorage, order.shop_id, fetchOrder)).resolves.toMatchObject({ status: "COMPLETED" });
    expect(localStorage.getItem(ACTIVE_ORDER_KEY)).toBeNull();
  });

  it("hides expired or settled QR codes", () => {
    const qr = { qr_id: "qr_a", display_url: "/qr.png", expires_at: "2026-11-29T00:00:00Z", provider: "mock" as const };
    const expires = Date.parse(qr.expires_at);
    expect(liveQr({ ...order, status: "AWAITING_PAYMENT", qr }, expires - 1)).toEqual(qr);
    expect(liveQr({ ...order, status: "AWAITING_PAYMENT", qr }, expires)).toBeNull();
    expect(liveQr({ ...order, qr }, expires - 1)).toBeNull();
  });
});

describe("printer feedback", () => {
  it("reports connection, shows pending feedback without blocking the queue, and clears success after two seconds", async () => {
    vi.useFakeTimers();
    localStorage.setItem("skipq.pos-printer", JSON.stringify(profile));
    let finish!: () => void;
    const print = vi.fn(() => new Promise<void>((resolve) => { finish = resolve; }));
    const connect = vi.fn().mockResolvedValue(print);
    const advance = vi.fn();
    await act(async () => root.render(<PrinterDemo connect={connect} onQueueAction={advance} />));
    expect(node.textContent).toContain("No Printer");
    await click("Connect");
    expect(connect).toHaveBeenCalledWith(profile);
    expect(node.textContent).toContain("Printer: Ready");
    await click("Print");
    expect(node.textContent).toContain("Printing Token #042");
    await click("Advance queue");
    expect(advance).toHaveBeenCalledOnce();
    await act(async () => finish());
    expect(node.textContent).toContain("Token #042 printed");
    act(() => vi.advanceTimersByTime(1999));
    expect(node.textContent).toContain("Token #042 printed");
    act(() => vi.advanceTimersByTime(1));
    expect(node.textContent).not.toContain("Token #042 printed");
  });

  it("keeps a printable 58 mm receipt after a Bluetooth failure and supports retry", async () => {
    localStorage.setItem("skipq.pos-printer", JSON.stringify(profile));
    const print = vi.fn().mockRejectedValueOnce(new Error("Bluetooth unavailable")).mockResolvedValueOnce(undefined);
    const connect = vi.fn().mockResolvedValue(print);
    const browserPrint = vi.spyOn(window, "print").mockImplementation(() => {});
    await act(async () => root.render(<PrinterDemo connect={connect} onQueueAction={() => {}} />));
    await click("Connect");
    await click("Print");
    expect(node.textContent).toContain("No Printer");
    expect(node.querySelector("dialog[open] .receipt-58")?.textContent).toContain("#042");
    expect(node.querySelector('[role="alert"]')?.textContent).toContain("receipt kept on screen");
    await click("Browser Print");
    expect(browserPrint).toHaveBeenCalledOnce();
    await click("Retry");
    expect(connect).toHaveBeenCalledTimes(2);
    expect(print).toHaveBeenCalledTimes(2);
    expect(node.querySelector("dialog[open]")).toBeNull();
    expect(node.textContent).toContain("Token #042 printed");
  });

  it("opens the same receipt when no printer is connected", async () => {
    const connect = vi.fn();
    await act(async () => root.render(<PrinterDemo connect={connect} onQueueAction={() => {}} />));
    await click("Print");
    expect(node.querySelector("dialog[open] .receipt-58")).not.toBeNull();
    expect(connect).not.toHaveBeenCalled();
  });

  it("encodes a plain-text receipt between ESC/POS reset and feed commands", () => {
    const bytes = formatEscPos({ ...order, order_id: "ABC" + String.fromCharCode(27) + "def" });
    expect([...bytes.slice(0, 2)]).toEqual([27, 64]);
    expect(new TextDecoder().decode(bytes.slice(2, -3))).toBe(
      ["SKIPQ", "Token #042", "Order ABC?def", "2026-11-29", "INR 65.00", ""].join("\n")
    );
    expect([...bytes.slice(-3)]).toEqual([27, 100, 3]);
  });

  it("includes prep instructions and quantities in the kitchen printout", () => {
    const bytes = formatEscPos({ ...order, items: [{
      item_label: "Ginger Tea", quantity: 2, modifiers: ["Less sugar"], takeaway: true,
    }] }, "kitchen");
    const text = new TextDecoder().decode(bytes.slice(2, -3));
    expect(text).toContain("SKIPQ KITCHEN");
    expect(text).toContain("2 x Ginger Tea\n  Less sugar\n  Parcel");
    expect(text).not.toContain("INR");
  });
});
