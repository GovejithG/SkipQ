# SkipQ build checklist

Bootstrap review is the entry gate for Phase 1. The skill labels below identify ownership. Explicit-only skills require a user request naming each `$skill-name`, including each of the two Phase 7 skills.

## Out of Scope for v1

- Real SMS OTP gateways. Print Owner OTPs only to the FastAPI console in local development.
- GST invoice formatting.
- Capacitor packaging for Google Play or the App Store.
- Multi-branch Owner hierarchies.
- Loyalty points.

## Phase 1 — Repo Skeleton, SQLAlchemy Models, Alembic & Seed Data

Skill `$db-ledger-and-reconciliation`

- [x] Turn the scaffold into installable backend and frontend workspaces and add the local requirements and Alembic configuration.
- [x] Create tenant-scoped SQLAlchemy models, initial migration, and atomic daily token counter with UTC storage and midnight IST rollover.
- [x] Add repeatable tea-shop seed data and isolate demo credentials.
- [x] Verify fresh migration and reseeding on SQLite with PostgreSQL-compatible constraints. Validate both shell workflows when their entry points are available.

After applying the migration, run `python -m app.seed` from `backend/` using the workspace venv. The seed uses local SQLite with both providers set to `mock`. It inserts the six menu items and preserves existing catalog edits on reruns. It creates no accounts or credentials.

## Phase 2 — Owner Auth, Cashier Device+PIN Auth, Customer Signed QR & RBAC

Skill `$auth-rbac-auditor`

- [x] Define the API and cookie contract for Owner password, local console-only OTP, and rotating refresh. Verify credentialed CORS reads explicit `ALLOWED_ORIGINS`.
- [x] Wire shop-bound Cashier and Kitchen device sessions, staff PIN lockout, and logout.
- [x] Exchange signed entry QR claims for a scoped anonymous session with rate limits and kiosk reset.
- [x] Enforce the central RBAC matrix, encrypted gateway secrets, tenant isolation, and immutable audit logging.

From `backend/`, use the workspace venv to run `python -m app.modules.auth_rbac.setup init-local` if the root `.env` is missing. This command generates separate JWT, QR signing, and gateway encryption keys. Then apply `python -m alembic upgrade head` and run `python -m app.seed` to obtain the demo shop ID. Provision an Owner with `python -m app.modules.auth_rbac.setup create-owner <shop_id> <email-or-phone>`. Enter the password at the prompt. For optional OTP on a local account, enable `DEV_CONSOLE_OTP` in development and pass `--otp` when provisioning the Owner.

Browser screens use the [authentication handoff](ARCHITECTURE.md#authentication-and-browser-handoff) in Phase 6. The Phase 2 test suite verifies the API contract with HTTPS request URLs and mock providers.

## Phase 3 — Menu Catalog, Deterministic Pricing & Razorpay Sandbox/Mock Webhooks

Skill `$pricing-and-payment-guard`

- [x] Build the shop menu and stock contract, checkout validation, and integer-paise quote engine.
- [x] Add fixed-amount single-use UPI QR checkout, Payment Downtime checks, and Fetch QR status fallback. Enforce a 3-to-5-minute QR TTL and verify late credits reconcile without dispatch.
- [x] Verify HMAC before accepting credit and make both webhook and Cashier cash settlement atomic and idempotent.
- [x] Wire the signed mock webhook trigger and verify lifecycle, void, and refund semantics.

The backend routes run with `PAYMENT_PROVIDER=mock` and no Razorpay credentials. The Razorpay adapter is covered by stubbed HTTP contract tests. Verify with a merchant sandbox and its signed webhook before switching the shop to live UPI. For local QR expiry and refund processing, run the reconciliation command in the [payment contract](ARCHITECTURE.md#payment-providers).

## Phase 4 — Voice Pipeline (Sarvam + Local Mock), Keyterms & Guardrails

Skill `$voice-pipeline-engineer`

- [x] Implement Push-to-Talk constraints and Sarvam ASR/TTS adapters with per-shop keyterms.
- [x] Add strict structured extraction and live catalog validation, with Sarvam Chat Completions and a deterministic mock.
- [x] Keep uploads in `io.BytesIO` through ASR and verify SkipQ closes the buffer without disk spooling.
- [x] Emit one structured log per voice order with final manual-edit metadata. Enforce the daily per-shop cap before provider requests and verify the tap fallback.
- [x] Exercise code-mixed phrases, injection resistance, low-confidence correction, and the three-second tap-menu fallback.

The voice preview is available in Vite development mode at `/voice-preview/:shop_id`. Use a signed Customer entry URL and replace `/order/` with `/voice-preview/`, preserving `sig` and `exp`. Start Uvicorn on loopback port `8000`. To serve the preview over trusted local HTTPS, set `SKIPQ_DEV_TLS_CERT` and `SKIPQ_DEV_TLS_KEY` to your local certificate and key paths before starting Vite. Add the frontend origin to `ALLOWED_ORIGINS` if it differs from the example.

Verification uses mock voice, a stubbed Sarvam SDK transport, WebM and MP4 fixtures, and simulated browser microphones. Live Sarvam latency and physical Android/iOS recording and playback still require device verification.

## Phase 5 — Realtime WebSockets, Reconnect Catch-Up & KDS/Token Sync

Skill `$kds-realtime-builder`

- [x] Publish committed paid/status events to authorized shop staff and per-order customer rooms.
- [x] Implement durable replay with `last_event_id`, matching snapshots, and live catch-up.
- [x] Verify one-tap Kitchen transitions, chimes and visual alerts, and thermal printer fallback in automated tests.

The Vite development previews use the same local HTTPS setup as the voice preview. Open `/realtime-preview/pos` for a paired Cashier or Kitchen account. A Customer can save a draft in the voice preview, send it for cash approval, and follow **Open live token status**. Use the Cashier preview to approve cash and a separately paired Kitchen session to advance the token. Physical Bluetooth thermal printing still requires device verification.

## Phase 6 — 3-UI Frontend — Customer `/order`, Cashier `/pos`, Owner `/admin`

Skill `$multi-ui-frontend-architect`

- [x] Deliver mobile ordering with signed entry, thumb-zone Push-to-Talk, cached tap fallback, QR modal, and live token status. Add the mic privacy notice and restore authorized payment/token status after mobile UPI app switches.
- [x] Deliver the Cashier split-screen queue with stock toggles, cash approvals, voids, keyboard shortcuts, and a restricted Kitchen view. Include Bluetooth status, print progress, and the browser-printable 58 mm receipt fallback.
- [x] Deliver Owner catalog and alias CRUD, staff and device management, payment settings, signed QR preview, and audit logs.
- [x] Verify role guards and cover UPI recovery, printer feedback, and ESC/POS formatting in frontend tests.
- [ ] Connect the Owner daily sales, shift reconciliation, and voice provider views when the backend exposes their data.

## Phase 7 — Security/QA Stress Tests & Live Demo Verification

Skills `$qa-and-demo-verifier` + `$webapp-testing`

- [x] Verify injection rejection, catalog grounding, cross-tenant access, role enforcement, webhook authentication and idempotency, and atomic per-shop token allocation with Pytest.
- [x] Exercise role-based browser journeys, voice timeout fallback, QR expiry and late credits, mobile-sized UPI reload recovery, and reconnect replay with Playwright.
- [x] Rehearse the seeded demo with local voice and payment mocks. Verify mock transcription and reply, tap ordering, UPI settlement, Cashier cash approval, and Kitchen-to-customer handoff.

The Phase 7 run passed 42 Pytest tests, 23 frontend unit tests, three Playwright journeys in Chrome, and the production build. The browser rehearsal used a fresh SQLite database, a simulated microphone, mock payment credits, and a Pixel 7 viewport for UPI reload recovery. Physical Android and iOS app switches, live providers, PostgreSQL, and Bluetooth hardware still require separate verification.

To repeat the browser rehearsal, run `npm run test:e2e` from `frontend/` after installing the backend dependencies in the root `.venv` and running `npx playwright install chromium`. To use installed Chrome instead, set `SKIPQ_E2E_BROWSER_CHANNEL=chrome` for the test command. Playwright starts its own loopback servers on ports `5177` and `8017` and seeds a temporary SQLite database with mock providers.
