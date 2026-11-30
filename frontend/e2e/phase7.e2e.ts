import { execFileSync } from "node:child_process";
import { devices, expect, test, type APIRequestContext, type Page, type WebSocketRoute } from "@playwright/test";

const origin = "http://127.0.0.1:5177";
const browserProof = { Origin: origin, "X-SkipQ-CSRF": "1" };
const shopId = "6bf95a88f5d653159a704920ccb0392e";
const owner = { shop_id: shopId, identifier: "owner@example.test", password: "Playwright fixture password 42!" };
const pin = "2864";

async function ownerAccess(request: APIRequestContext) {
  const login = await request.post("/api/admin/auth/login", { data: owner, headers: browserProof });
  expect(login.ok()).toBe(true);
  return { ...browserProof, Authorization: "Bearer " + (await login.json()).access_token };
}

async function entry(request: APIRequestContext, headers: Record<string, string>) {
  const response = await request.post("/api/admin/customer-qr", { headers, data: { valid_for_seconds: 300 } });
  expect(response.ok()).toBe(true);
  return (await response.json()).url as string;
}

async function staff(page: Page, request: APIRequestContext, headers: Record<string, string>, role: "CASHIER" | "KITCHEN") {
  const user = await request.post("/api/admin/staff", { headers, data: { role, pin } });
  const device = await request.post("/api/admin/devices", { headers });
  expect(user.ok()).toBe(true);
  expect(device.ok()).toBe(true);
  await page.goto("/pos");
  await page.getByRole("button", { name: "Pair a new device" }).click();
  await page.getByLabel("Enrollment code").fill((await device.json()).enrollment_code);
  await page.getByRole("button", { name: "Pair device" }).click();
  await expect(page.getByText("Paired to SkipQ Demo Tea Counter")).toBeVisible();
  await page.getByLabel("Staff ID").fill((await user.json()).id);
  await page.getByLabel("Staff PIN").fill(pin);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByText("Live", { exact: true })).toBeVisible();
}

async function holdMic(page: Page) {
  const mic = page.getByRole("button", { name: "Hold to Speak" });
  const box = await mic.boundingBox();
  expect(box).not.toBeNull();
  await page.mouse.move(box!.x + box!.width / 2, box!.y + box!.height / 2);
  await page.mouse.down();
  await expect(page.getByRole("button", { name: "Release to send" })).toBeVisible();
  // A short capture lets the real MediaRecorder encode its first audio frame.
  await page.waitForTimeout(350);
  await page.mouse.up();
}

async function upi(page: Page) {
  await page.getByRole("button", { name: "Order by tapping" }).click();
  await page.getByRole("button", { name: /Ginger Tea/ }).click();
  await page.getByRole("button", { name: "Review total" }).click();
  await page.getByRole("button", { name: "Pay by UPI" }).click();
  await expect(page.getByRole("img", { name: "UPI checkout QR code" })).toBeVisible();
  return await page.evaluate(() => JSON.parse(localStorage.getItem("skipq.active-order")!).order_id) as string;
}

test("rehearses mock voice, cash approval, and the Kitchen handoff across a reconnect", async ({ browser, page, request }) => {
  await page.goto("/admin");
  await page.getByLabel("Shop ID").fill(shopId);
  await page.getByLabel("Email or phone").fill(owner.identifier);
  await page.getByLabel("Password").fill(owner.password);
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Overview" })).toBeVisible();
  await page.getByRole("link", { name: "Menu & aliases" }).click();
  await page.getByRole("button", { name: "Add category" }).click();
  await page.getByLabel("Category name").fill("Bakery");
  await page.getByRole("button", { name: "Save category" }).click();
  await expect(page.getByText("Category added.")).toBeVisible();
  await page.getByRole("row", { name: /Egg Puff/ }).getByRole("button", { name: "Edit" }).click();
  await page.getByRole("combobox", { name: "Category", exact: true }).selectOption({ label: "Bakery" });
  await page.getByRole("button", { name: "Save item" }).click();
  await expect(page.getByRole("row", { name: /Egg Puff/ })).toContainText("Bakery");

  const headers = await ownerAccess(request);
  const cashier = await browser.newPage({ baseURL: origin });
  const kitchen = await browser.newPage({ baseURL: origin });
  const customer = await browser.newPage({ baseURL: origin });
  try {
    await staff(cashier, request, headers, "CASHIER");
    await staff(kitchen, request, headers, "KITCHEN");
    await expect(kitchen.getByRole("heading", { name: "Cash approvals" })).toHaveCount(0);
    await expect(cashier.getByRole("heading", { name: "Cash approvals" })).toBeVisible();
    await expect(cashier.getByRole("region", { name: "Bakery" })).toContainText("Egg Puff");

    let socket: WebSocketRoute | undefined;
    let allowReconnect = true;
    let replayedReady = false;
    const cursors: string[] = [];
    await customer.routeWebSocket(/\/ws\/order\//, (route) => {
      socket = route;
      const cursor = new URL(route.url()).searchParams.get("last_event_id");
      if (cursor) cursors.push(cursor);
      if (!allowReconnect) { void route.close(); return; }
      const upstream = route.connectToServer();
      upstream.onMessage((message) => {
        if (typeof message === "string") {
          const frame = JSON.parse(message);
          if (frame.replayed && frame.data?.status === "READY") replayedReady = true;
        }
        route.send(message);
      });
    });

    await customer.goto(await entry(request, headers));
    await expect(customer.getByText("SkipQ Demo Tea Counter", { exact: true })).toBeVisible();
    await expect(cashier.getByText("Cashier POS · SkipQ Demo Tea Counter", { exact: true })).toBeVisible();
    await expect(customer.getByRole("region", { name: "Teas" })).toContainText("Ginger Tea");
    await expect(customer.getByRole("region", { name: "Bakery" })).toContainText("Egg Puff");
    const snacks = customer.getByRole("region", { name: "Snacks" });
    await expect(snacks).toContainText("Samosa");
    await expect(customer.getByRole("button", { name: /Samosa/ })).toHaveCount(0);
    const samosaStock = cashier.getByRole("region", { name: "Snacks" }).locator(".stock-row").filter({ hasText: "Samosa" });
    await samosaStock.getByRole("button", { name: "In stock" }).click();
    await expect(snacks.getByText("Sold out")).toBeVisible({ timeout: 8000 });
    await samosaStock.getByRole("button", { name: "Sold out" }).click();
    await expect(snacks.getByText("Sold out")).toHaveCount(0, { timeout: 8000 });
    await customer.getByRole("button", { name: "Order by tapping" }).click();
    await customer.getByRole("button", { name: /Ginger Tea/ }).click();
    await customer.getByRole("button", { name: "Review total" }).click();
    await customer.getByRole("button", { name: "Pay cash" }).click();
    await expect(cashier.getByRole("button", { name: "Approve" })).toBeVisible();
    await customer.reload();
    await expect(customer.getByRole("heading", { name: "Waiting for cash approval" })).toBeVisible();
    await customer.getByText("View menu", { exact: true }).click();
    await expect(customer.getByRole("region", { name: "Bakery" })).toContainText("Egg Puff");
    await customer.getByRole("button", { name: "Cancel cash request" }).click();
    await customer.getByRole("button", { name: "Confirm cancellation" }).click();
    await expect(customer.getByRole("heading", { name: "Order cancelled" })).toBeVisible();
    await expect(cashier.getByRole("button", { name: "Approve" })).toHaveCount(0);
    await customer.getByRole("button", { name: "Start another order" }).click();
    const extracted = customer.waitForResponse((response) => response.url().endsWith("/voice/extract"));
    const spoken = customer.waitForResponse((response) => response.url().endsWith("/voice/reply"));
    await holdMic(customer);
    expect((await extracted).ok()).toBe(true);
    expect((await spoken).ok()).toBe(true);
    await expect(customer.getByRole("heading", { name: "Your order" })).toBeVisible();
    await expect(customer.locator(".cart-line")).toContainText("Ginger Tea");
    await customer.getByRole("button", { name: "Review total" }).click();
    await customer.getByRole("button", { name: "Pay cash" }).click();
    await cashier.getByRole("button", { name: "Approve" }).click();
    await expect(customer.getByRole("heading", { name: "Payment received" })).toBeVisible();
    await expect(cashier.getByRole("list", { name: "Order items" })).toContainText("Ginger Tea");
    await expect(kitchen.getByRole("list", { name: "Order items" })).toContainText("Ginger Tea");
    await kitchen.getByRole("button", { name: "Print kitchen ticket" }).click();
    const ticket = kitchen.getByRole("article", { name: "58 mm kitchen ticket" });
    await expect(ticket).toContainText("1×");
    await expect(ticket).toContainText("Ginger Tea");
    await expect(ticket).not.toContainText("Total");
    await kitchen.getByRole("button", { name: "Close dialog" }).click();
    await kitchen.getByRole("button", { name: "Start preparing" }).click();
    await expect(customer.getByRole("heading", { name: "Being prepared" })).toBeVisible();

    allowReconnect = false;
    await socket!.close({ code: 1012, reason: "Test reconnect" });
    await kitchen.getByRole("button", { name: "Mark ready" }).click();
    await expect(kitchen.getByRole("button", { name: "Mark collected" })).toBeVisible();
    allowReconnect = true;
    await expect.poll(() => replayedReady).toBe(true);
    expect(cursors.length).toBeGreaterThan(0);
    await expect(customer.getByRole("heading", { name: "Ready to collect" })).toBeVisible();
    await kitchen.getByRole("button", { name: "Mark collected" }).click();
    await expect(customer.getByRole("heading", { name: "Collected" })).toBeVisible();
    await cashier.goto("/admin");
    await expect(cashier.getByRole("heading", { name: "Owner sign-in" })).toBeVisible();
  } finally {
    await Promise.all([cashier.close(), kitchen.close(), customer.close()]);
  }
});

test("uses the tap fallback after the browser voice deadline", async ({ page, request }) => {
  const headers = await ownerAccess(request);
  await page.route("**/api/order/voice/extract", async (route) => {
    await new Promise((resolve) => setTimeout(resolve, 3500));
    await route.abort().catch(() => {});
  });
  await page.goto(await entry(request, headers));
  await holdMic(page);
  await expect(page.getByText("Voice took too long. You can tap to order.")).toBeVisible();
  await page.getByRole("button", { name: /Ginger Tea/ }).click();
  await expect(page.getByRole("heading", { name: "Your order" })).toBeVisible();
});

test("restores mobile-sized UPI checkout after reload and rejects a late mock credit", async ({ browser, request }) => {
  const headers = await ownerAccess(request);
  const customer = await browser.newPage({ ...devices["Pixel 7"], baseURL: origin });
  const cashier = await browser.newPage({ baseURL: origin });
  try {
    await staff(cashier, request, headers, "CASHIER");
    const entryUrl = await entry(request, headers);
    await customer.goto(entryUrl);
    const active = await upi(customer);
    await customer.reload();
    await expect(customer.getByRole("img", { name: "UPI checkout QR code" })).toBeVisible();
    await customer.getByRole("button", { name: "Simulate Payment" }).click();
    await expect(customer.getByText("Ask a Cashier to confirm this demo payment.")).toBeVisible();
    await cashier.getByRole("button", { name: "Demo payment", exact: true }).click();

    async function credit(id: string) {
      await cashier.getByLabel("Order ID").fill(id);
      const pending = cashier.waitForResponse((response) => response.url().endsWith("/" + id + "/simulate-credit"));
      await cashier.getByRole("button", { name: "Simulate Payment", exact: true }).click();
      const response = await pending;
      expect(response.ok()).toBe(true);
      return (await response.json()).outcome;
    }
    expect(await credit(active)).toBe("SETTLED");
    await expect(customer.getByRole("heading", { name: "Payment received" })).toBeVisible();
    await expect(customer.locator(".customer-slip .slip-number")).toHaveText(/^#\d+$/);
    await expect(cashier.getByRole("article").filter({ hasText: "UPI" })).toContainText("Ginger Tea");

    await customer.context().clearCookies();
    await customer.goto(entryUrl);
    const expiring = await upi(customer);
    const python = process.platform === "win32" ? "../.venv/Scripts/python.exe" : "../.venv/bin/python";
    execFileSync(python, ["e2e_backend.py", "expire", expiring], { cwd: "../backend" });
    await customer.reload();
    await expect(customer.getByRole("heading", { name: "Order cancelled" })).toBeVisible();
    await expect(customer.getByRole("img", { name: "UPI checkout QR code" })).toHaveCount(0);
    expect(await credit(expiring)).toBe("LATE_CREDIT");
    await expect(customer.getByRole("heading", { name: "Order cancelled" })).toBeVisible();
    await expect(customer.locator(".customer-slip .slip-number")).toHaveText("Pending");
  } finally {
    await Promise.all([cashier.close(), customer.close()]);
  }
});
