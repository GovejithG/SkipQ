# SkipQ

SkipQ is a voice-first ordering and kitchen queue for tea shops, bakeries, and snack counters. Customers scan the shop’s QR, speak their order, review the cart, and choose UPI or cash. When payment is confirmed, the customer gets a token and Kitchen receives an itemized preparation ticket.

## How it works

| Screen | What it does |
| --- | --- |
| **Customer** | Opens a signed shop link. Hold to speak, review quantities and prices, or switch to tap ordering. Follow payment and token status. |
| **Cashier POS** | Approves cash after collecting it, updates stock, and prints itemized receipts. |
| **Kitchen** | Sees paid orders with quantities, modifiers, and parcel instructions. Marks orders preparing, ready, and collected. Can print a 58 mm kitchen ticket. |
| **Owner** | Manages the shop’s menu, categories, dialect aliases, staff, devices, and signed customer QR. |

FastAPI and SQLAlchemy handle shop-scoped catalog, order, and payment state. The backend checks voice suggestions against the in-stock menu and calculates prices in integer paise. WebSockets deliver committed updates and replay missed events. The frontend uses React, TypeScript, Vite, and Tailwind CSS. Local setup uses SQLite and Alembic.

## Run with Docker Compose

From the repository root, run:

```sh
docker compose up --build
```

Open [SkipQ on port 3000](http://localhost:3000). The demo uses mock voice and payments and starts without a `.env` file or API keys. Compose generates internal signing keys and stores them alongside SQLite in its Docker volume.

To try the customer-to-kitchen flow, open **Owner workspace**, register a shop with the sample tea-shop menu, and generate its signed customer link under **Providers & QR**. Use **Staff & devices** to enroll a Cashier and Kitchen device. Staff sign in through **Staff POS**.

## Run locally on Windows

Use Python 3.11 or later and Node.js 20.19+ in the 20.x line, or Node.js 22.12 or later. The default setup uses mock voice and mock UPI and needs no provider keys.

From the repository root, start the backend in PowerShell. If `py -3.11` is unavailable, check `python --version` and use `python -m venv .venv` as the first command with a supported version.

```powershell
py -3.11 -m venv .venv
Set-Location backend
..\.venv\Scripts\python.exe -m pip install -r requirements.txt
..\.venv\Scripts\python.exe -m app.modules.auth_rbac.setup init-local
..\.venv\Scripts\python.exe -m alembic upgrade head
..\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

Run `init-local` once. It creates the root `.env` with distinct local secrets. On an existing setup, keep your current `.env` and confirm it allows the exact frontend origin.

From the repository root in a second PowerShell window, start the frontend.

```powershell
Set-Location frontend
npm.cmd ci
npm.cmd run dev -- --host 127.0.0.1 --port 5173 --strictPort
```

Open [Owner Admin](http://127.0.0.1:5173/admin) in Chrome, choose **Register your shop**, and keep **Start with a sample tea-shop menu** selected. Registration creates your Owner account and displays the shop ID. Follow the [Bash setup commands](AGENTS.md#bash) if you use Bash. For a physical phone, use a reachable, trusted HTTPS frontend origin and add it to `ALLOWED_ORIGINS`.

## Rehearse the demo

1. In **Admin → Staff & devices**, create a Cashier and a Kitchen account and enroll a device for each. Keep the generated staff IDs and the PINs you choose.
2. Open [POS](http://127.0.0.1:5173/pos), pair with your shop’s enrollment code, and sign in with the Cashier staff ID and PIN. Use a separate browser profile or isolated context for the paired Kitchen session so both roles can stay signed in.
3. From **Admin → Providers & QR**, click **Generate signed QR** and **Open customer menu**. Check that the customer and staff pages show the same shop name. The entry QR opens the order page and lasts 30 days by default. Printed signs for customer phones must use the deployed HTTPS origin.
4. Hold **Hold to Speak** and release to review the suggested order. Mock voice supplies a deterministic sample order. With live Sarvam, try “two ginger teas and a samosa.” **Order by tapping** opens the manual menu.
5. Select **Review total → Pay cash**. Approve the cash request in the Cashier POS. On the Kitchen screen, choose **Start preparing**, then **Mark ready**. The customer sees the ready token. Choose **Print kitchen ticket** for the 58 mm slip or its **Browser Print** preview.
6. To demonstrate UPI, choose **Pay by UPI** and use **Simulate Payment** from a browser with an authenticated Cashier session for the same shop. The mock QR is nonpayable. The checkout QR and the printed ordering QR serve different steps of the flow.

## Provider modes

- **Voice.** Keep `VOICE_PROVIDER=mock` for key-free setup and automated tests. To use live Sarvam speech recognition, extraction, and spoken confirmation, configure `VOICE_PROVIDER=sarvam` and `SARVAM_API_KEY` on the backend. Set `SARVAM_AUDIO_RETENTION_VERIFIED=true` after confirming the provider’s retention settings, then restart the backend. Live Sarvam has been verified locally with synthetic speech.
- **Payments.** Keep `PAYMENT_PROVIDER=mock` for the demo. The Razorpay adapter requests a fixed-amount, single-use UPI QR and requires a matching verified webhook before issuing a token. The adapter has automated contract coverage. A real merchant UPI transaction has yet to be verified.

## Verify changes

Run backend tests from `backend/` with `..\.venv\Scripts\python.exe -m pytest`. From `frontend/`, run `npm.cmd test` and `npm.cmd run build`.

For browser tests, run `npx.cmd playwright install chromium` once, then `npm.cmd run test:e2e` from `frontend/`. Set `$env:SKIPQ_E2E_BROWSER_CHANNEL = 'chrome'` before the test command to use installed Chrome. The suite starts its own local servers and temporary SQLite database with mock providers.

The Chrome journeys cover cash approval, kitchen tickets, reconnect, voice timeout fallback, and mock UPI recovery. The hosted-mode smoke test also exercised a signed customer entry, cash approval, and Kitchen updates against the production frontend served by FastAPI.

## Hosted demo on AWS EC2

The live demo runs on an Amazon EC2 instance in Sydney. The [Dockerfile](Dockerfile) builds the React frontend and serves it alongside FastAPI. A temporary Cloudflare Quick Tunnel provides HTTPS for microphone access on phones. The demo uses live Sarvam voice and simulated payments.

On startup, Alembic applies migrations and SkipQ seeds a sample tea counter if the SQLite database has no shops. The database lives on a Docker volume. The deployed Admin and POS use the EC2 database, so create the shop and pair its staff devices on the hosted site. Generate the signed customer QR from that shop's Admin page so its orders reach the same POS and Kitchen queue. A tunnel restart can change the public hostname and require a fresh link or QR.

The repository also includes an optional [Render Blueprint](render.yaml) configured for a free web service with ephemeral SQLite.

## Future improvements

### Doorstep voice counter for laundry and dhobi pickups

At the doorstep, a pickup worker sorting a bundle with both hands could say, “Four cotton shirts for wash and iron, one silk saree for dry cleaning with a coffee stain, and 3.5 kg of bedsheets.” SkipQ's voice pipeline could match garments and services to the business's rate card. An adapted pricing engine would calculate the price from garment counts and measured weights.

The worker and customer would review the service categories, quantities, stain notes, price, and promised return date together. On confirmation, the app would save the agreed terms and send an itemized WhatsApp receipt before the bag leaves. Any later price or service change would require customer approval. The existing fulfillment workflow could track the order through processing and return delivery, giving both sides a record if an item is reclassified or a delivery date slips.

See [Architecture](docs/ARCHITECTURE.md) for provider, authentication, and event contracts, and the [build checklist](docs/TASKS.md) for phase history.
