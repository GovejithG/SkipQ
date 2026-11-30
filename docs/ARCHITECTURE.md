# SkipQ architecture

## Runtime and tenant boundaries

SkipQ uses FastAPI, Uvicorn, SQLAlchemy 2.0, Alembic, Pydantic v2, and WebSockets on Python 3.11+. SQLite is the local default with foreign keys enabled. Keep the schema and transaction semantics PostgreSQL-ready. Pytest covers domain, API, and persistence behavior. React, TypeScript, Vite, and Tailwind serve three interfaces.

| Route | Principal | Responsibilities |
| --- | --- | --- |
| `/admin/*` | `OWNER` | Analytics, menu and price management, staff accounts, payment settings, and audit history |
| `/pos/*` | `CASHIER` | Live queue, stock toggles, cash approvals, voids, and paid-token chimes |
| `/pos/*`, kitchen view | `KITCHEN` | Live queue and fulfillment transitions |
| `/order/:shop_id?sig=...` | Anonymous `CUSTOMER` | Signed entry, Push-to-Talk or tap ordering, UPI QR checkout, and own token status |

Resolve `shop_id` and roles from a verified session, entry QR, or configured webhook endpoint. Match all route IDs against that trusted scope. Scope anonymous order reads by both shop and session, including WebSocket subscriptions. Keep locally cached menu data keyed by shop and catalog revision. The cached menu supports composing an order offline. Checkout revalidates the draft against the live catalog and returns the server quote.

Owner authentication uses an email or phone, a hashed password, and optional OTP. Issue a short-lived JWT and rotate refresh cookies with `HttpOnly`, `Secure`, and `SameSite=Strict`. Staff requires a registered shop-bound device and a hashed PIN with five-attempt lockout. Customer entry verifies an HMAC signature over the shop and expiry via the entry endpoint, issues an anonymous cookie, and removes the signature from the displayed URL. Rate-limit credential and customer entry paths by IP. Reset shared kiosk sessions after two minutes of inactivity. Validate origin and CSRF proof for cookie-authenticated mutations. Local mocks retain the same auth and use local HTTPS for Secure cookies.

Read the explicit comma-separated `ALLOWED_ORIGINS` list from the repository-root `.env` in local development and from the deployment environment in production. Trim entries and require exact HTTP(S) origins including scheme and port where applicable. Reject wildcard entries when FastAPI `CORSMiddleware` uses `allow_credentials=True`. Keep browser cookie requests credentialed, configure frontend and API to be same-site for `SameSite=Strict`, and use HTTPS for Secure cookies. Use only placeholders in `.env.example` and inject real production secrets at runtime. [FastAPI CORS](https://fastapi.tiangolo.com/tutorial/cors/)

When optional Owner OTP is exercised locally, print it only to the FastAPI dev console. Keep OTP values out of production logs and audit records. Real SMS OTP gateways are out of scope for v1.

### Authentication and browser handoff

- Send `credentials: "include"` for requests that use cookies. For auth mutations and protected browser writes, send `X-SkipQ-CSRF: 1` from an exact allowlisted `Origin`. The custom header requires a CORS preflight for cross-origin requests. Use HTTPS and the same site for frontend and API so the Secure, SameSite=Strict cookies are sent.
- Owner login sends `{shop_id, identifier, password}`. Keep the returned bearer access token in memory and send it on protected Admin requests. It expires after 10 minutes. On reload, use the seven-day refresh cookie to recover the session. Serialize refresh calls in the client and clear the session if rotation fails. Logout revokes the refresh family, and replay of an older refresh token revokes the family and its access tokens.
- Owner OTP is optional. A local OTP-enabled account receives HTTP 202 with `challenge_id` and `expires_in`. Submit `{challenge_id, code}` within five minutes. A challenge accepts up to five attempts and can be used once. Production OTP-enabled accounts require a delivery provider before they can sign in.
- An Owner enrolls a device and supplies its one-time pairing code to the Cashier or Kitchen browser within ten minutes. Pair once with `{shop_id, enrollment_code}`. Sign in on that device with `{shop_id, staff_id, pin}`. Five failed PIN attempts on the device trigger a 15-minute lockout across reloads and restarts. Revoking the device invalidates its active staff session.
- Customer entry links include `sig` and `exp` as well as the URL shop ID. Exchange those values once for a shop-bound cookie. Remove `sig` and `exp` from the displayed URL. Clear local order state on a 401 or after two minutes of inactivity. Use server-verified session and shop ownership for order status.
- Gateway credentials are encrypted per shop using `GATEWAY_ENCRYPTION_KEY` from the runtime environment. Admin payment settings return configuration status and provider mode. The migration prevents mutation of stored audit records.

## SQLAlchemy schema

Store money in integer paise and timestamps in UTC. Derive the token business date from the UTC allocation instant using `zoneinfo.ZoneInfo("Asia/Kolkata")`. Reset each shop's counter at 12:00 AM IST (18:30 UTC on the preceding UTC date). Include Python `tzdata` for environments without system IANA data, including Windows. For tenant-scoped references use composite foreign keys carrying `shop_id` and corresponding unique targets. Prefer opaque external IDs and explicit uniqueness and check constraints in migrations.

| Model | Fields and constraints |
| --- | --- |
| `Shop` | `id`, name, timezone, catalog revision, currency (INR), status, encrypted gateway credentials, opaque unique webhook endpoint key, timestamps |
| `User` | `id`, `shop_id`, role, normalized email/phone where applicable, password or PIN hash, enabled flag, optional OTP configuration. Owner identifiers are unique within a shop. Anonymous customers have no user row. |
| `DeviceSession` | `id`, `shop_id`, kind (registered staff device or anonymous customer), staff user where applicable, device credential digest, expiry, revocation, persistent failed-attempt count and lockout deadline. Shop membership is enforced for staff credentials. |
| `MenuItem` | `id`, `shop_id`, localized labels, `aliases` (non-null JSON array of regional or dialect slang strings, default `[]`, e.g. `["adrak chai", "inji chaya", "shunti tea"]`), approved modifiers, unit and parcel prices in paise, tax category, active and in-stock flags, catalog revision reference |
| `DailyTokenCounter` | Composite primary key `(shop_id, business_date)`, `last_number` with a nonnegative constraint. Atomic increment returns the allocated value. |
| `Order` | `id`, `shop_id`, customer session, status, quote revision, subtotal/parcel/tax/total paise, currency, sanity flag, payment method, paid timestamp, token date/number, version. Unique `(shop_id, token_date, token_number)` for issued tokens. Token fields are assigned together. |
| `OrderItem` | `id`, `shop_id`, order and menu item references, item label and modifier snapshot, positive quantity, unit price and line totals in paise |
| `PaymentWebhookEvent` | `id`, `shop_id`, provider and account, provider event ID, event type, QR/payment identifiers, body digest, received/processed timestamps, processing outcome. Unique `(shop_id, provider, provider_account_id, provider_event_id)`. Store only the data needed for replay and reconciliation. |
| `AuditLog` | `id`, `shop_id`, actor/session, action, target, allowlisted before/after details, request ID, timestamp. Append-only. Store no tokens, credentials, or PINs. |

Phase 1 seed data sets the Ginger Tea aliases to `["adrak chai", "inji chaya", "shunti tea"]` under the seeded shop and uses `[]` for items with no aliases. Each alias resolves to that shop's exact Ginger Tea `item_id`.

Supporting records include expiring auth sessions and refresh-token families, checkout attempts, append-only payment/refund ledger entries, operation idempotency records, and the durable realtime outbox. Each checkout attempt binds the shop, order, quote, provider account, QR ID, and UTC `expires_at`. Enforce uniqueness for provider payment application and one settled payment per order. Persist cash approval evidence and void reasons with the corresponding audit record. Ledger reconciliation groups captured UPI, approved cash, voids, and completed refunds by shop and shift, with unmatched provider credits surfaced for review.

## Order and provider contracts

### Pricing and state changes

The pricing engine accepts `items: [{item_id, quantity, modifiers, takeaway}]`. It calculates integer-paise line subtotals and applies the parcel fee per takeaway unit. It applies the item's `tax_bps` to each line's subtotal plus parcel charges and rounds half up to a whole paisa. Items default to zero tax until configured. Checkout revalidates the catalog and frozen quote before accepting `{method, version}`. A price or availability change requires the customer to review an updated draft. Flag more than 15 units or a total above ₹2,000 for review.

| Transition | Authority and effect |
| --- | --- |
| `DRAFT → AWAITING_PAYMENT` | Customer checks out against the current server quote and chooses UPI or cash. |
| `AWAITING_PAYMENT → PAID` | Verified matching UPI credit or authenticated Cashier cash approval. Allocate the daily token within this transaction. |
| `PAID → PREPARING → READY → COMPLETED` | Authorized Kitchen staff advances fulfillment one step at a time. |
| `DRAFT / AWAITING_PAYMENT / PAID / PREPARING / READY → VOIDED` | Cashier or Owner records a reason. Keep any issued token and close an open QR where possible. Record any refund or cash reversal independently. A late provider credit against a voided order requires reconciliation. |
| `AWAITING_PAYMENT → VOIDED` | The server expires a stale UPI order with `QR_EXPIRED`. Verified credits arriving after expiry go to reconciliation. |
| `AWAITING_PAYMENT → VOIDED` | The customer can cancel their own pending cash request before handing cash to the cashier. Cancellation and cash approval serialize on the same shop lock. |

`COMPLETED` and `VOIDED` are terminal operational states. Serialize competing payment, fulfillment, and void operations on the order. Commit payment evidence, transition, daily counter update, token assignment, and durable event in one transaction. Retries return the committed token or outcome. A settled order cannot settle again even when one payment generates multiple webhook deliveries.

### Payment providers

The payment interface creates and fetches QR attempts, checks UPI downtime, verifies provider events, and requests supported refunds. Razorpay checkout creates a single-use `upi_qr` with `fixed_amount: true` and `payment_amount` in paise. Reserve the checkout before calling Razorpay. If the QR creation response is lost, keep the attempt reserved until expiry and let the customer check status. This prevents retries from creating another QR for the same order. A confirmed downtime check failure restores the draft so the customer can choose cash. [Create QR](https://razorpay.com/docs/api/qr-codes/create) · [Payment Downtime API](https://tfs.np.razorpay.in/docs/api/payments/downtime)

Select credentials by the configured webhook endpoint. Verify `X-Razorpay-Signature` using HMAC-SHA256 over the raw body and a constant-time comparison. Only then parse `qr_code.credited` and match provider account, stored QR, captured payment, amount, and currency. Deduplicate verified delivery IDs and payment IDs. Return success after a durable commit or recognition of an already processed delivery. [QR events](https://razorpay.com/docs/webhooks/qr-codes) · [Webhook validation](https://razorpay.com/docs/webhooks/validate-test)

When delivery is delayed, `GET /api/order/orders/{order_id}?refresh_payment=true` performs bounded server-side Fetch QR polling. `CREDIT_REPORTED` means a credit was reported and the verified webhook is still pending. Poll results and client callbacks cannot settle an order or mint a token. With `PAYMENT_PROVIDER=mock`, the QR is a nonpayable demo image and the Cashier-only simulator signs an event for the same webhook path. [Fetch QR](https://razorpay.com/docs/api/qr-codes/fetch-with-id)

Choose a 3-to-5-minute QR TTL (default five minutes). Send the corresponding Razorpay `close_by` and persist the effective cutoff as UTC `expires_at` on the checkout attempt, using the earlier of the app deadline and the returned provider cutoff. Do not display a QR outside that window. At `now >= expires_at`, hide the QR, reject settlement, and atomically move a stale UPI `AWAITING_PAYMENT` order to `VOIDED` with reason `QR_EXPIRED`. Enforce the deadline on checkout/status and webhook processing even if a cleanup worker runs late. Serialize expiry and settlement on the order. A committed paid order stays paid. Record any verified credit received after expiry for reconciliation and refund handling without minting a token or reopening the order. Close still-open provider QRs and require a new order and checkout for another attempt. [Razorpay QR expiry](https://razorpay.com/docs/api/qr-codes/create)

Persist only the active `order_id` and `shop_id` in Customer UI `localStorage` before switching to GPay or PhonePe. On reload or app return, use the pointer only if the shop matches the current route and the existing anonymous session authorizes the order. Fetch live status before rendering payment or token state and reconnect the order WebSocket. Clear the pointer on shop change, kiosk reset, invalid session, inaccessible order, or terminal order status. Keep QR payloads and credentials out of storage.

Run `python -m app.modules.payment_webhooks.reconcile` from `backend/` to process a batch of stale checkouts, QR closures, and refunds. Add `--interval 5` to run it as a worker. Refund jobs use a stable Razorpay idempotency key and poll submitted refunds, while cash reversals remain manual. Provider failure leaves a visible pending or failed reconciliation record. The worker handles only its configured `PAYMENT_PROVIDER`. [Razorpay refund idempotency](https://hdfcbank-collectnow-docs.razorpay.com/api/refunds/normal-refunds-idempotent/)

### Voice providers

Sarvam AI is the sole live provider for speech-to-text, order extraction, and text-to-speech. Use one backend client from the official `sarvamai` Python SDK, `AsyncSarvamAI`, with `api_subscription_key` read from the server's `SARVAM_API_KEY` environment variable. Use `VOICE_PROVIDER=sarvam` with a key after confirming audio retention and setting `SARVAM_AUDIO_RETENTION_VERIFIED=true`. Use `VOICE_PROVIDER=mock` for zero-cost local development, demos, and automated tests. The mock uses a deterministic menu phrase and a short confirmation chime through the same validation path, with no network calls. [Sarvam SDK](https://docs.sarvam.ai/api/getting-started/sdks)

1. **ASR.** Use SDK Speech-to-Text with `model="saaras:v4"` and `language_code="unknown"` for automatic language detection. Set `SARVAM_ASR_MODE` to `codemix` (default) or `translate` for English-normalized dialect input. Preserve the detected spoken language separately from the transcript. Enforce a 20-second clip cap in the browser and at the adapter boundary, within the 30-second REST limit. In either mode, send up to 50 distinct active, in-stock shop menu names and aliases as `keyterms`, each at most 64 characters. Read the current catalog on each new request so stock and alias edits apply immediately. [Saaras REST API](https://docs.sarvam.ai/api/api-guides-tutorials/speech-to-text/rest-api) · [Sarvam keyterms](https://docs.sarvam.ai/api/api-guides-tutorials/speech-to-text/how-to/keyterms)
2. **Order extraction.** Call Sarvam Chat Completions with `model="sarvam-105b-conversations"` and `temperature=0.2`. This model runs with reasoning off. Request structured JSON with `response_format`. Provide the untrusted transcript and a JSON snapshot of the current shop's active, in-stock menu containing exact `item_id` values, names, `aliases`, and approved modifiers. The response shape is `items: [{item_id, quantity, modifiers}]`, `detected_language`, and `confidence_score`. Strict Pydantic v2 validation rejects malformed output, extra fields, nonpositive quantities, and scores outside 0–1. Validate each ID and modifier against the live catalog, reject hallucinated or unavailable IDs, and ask for clarification when an alias is ambiguous. Use the ASR language for the confirmed result and locale selection, including when the transcript was translated. Results below 0.75 confidence offer a visible amber cue and one-tap correction. Pricing remains in the deterministic engine. [Sarvam Chat Completions](https://docs.sarvam.ai/api/token-factory/chat-completions)
3. **TTS.** Call SDK Text-to-Speech with `model="bulbul:v4-flash"` to speak a short confirmation of validated order details in the customer's detected language or supported code-mix. Use `text_to_speech.convert_stream` when it helps playback start sooner. Target audible confirmation within three seconds on the warm path, and provide a text confirmation when the locale or playback is unavailable. [Bulbul](https://docs.sarvam.ai/api/api-guides-tutorials/models/bulbul) · [TTS streaming API](https://docs.sarvam.ai/api-reference/text-to-speech/convert-stream)

### Ephemeral voice audio and usage

Use bounded, memory-only multipart parsing into `io.BytesIO` for customer audio. Forward that buffer to Sarvam ASR and close it and discard all audio references immediately after transcription or on error, timeout, or cancellation, before extraction or TTS. Keep raw audio out of browser persistence, disk, temporary files, cloud storage, logs, and request capture across the proxy and application. FastAPI's default multipart file path can spool to disk, so use a bounded streaming parser with no disk backing. Confirm Sarvam's retention settings for live ASR audio before deploying the no-save notice. [FastAPI request files](https://fastapi.tiangolo.com/tutorial/request-files/) · [Sarvam retention settings](https://docs.sarvam.ai/api/platform/faq)

Use `DAILY_VOICE_CAP_PER_SHOP` (default 500) to atomically admit new voice requests per trusted `shop_id` and IST business date before calling Sarvam. Admit at most the configured count across workers. Bind follow-up TTS to an admitted request and deduplicate retries so they cannot bypass the cap. Return HTTP 429 with `code: VOICE_DAILY_CAP_REACHED` on exhaustion. The Customer UI immediately opens `TapFallbackMenu` with a friendly banner.

Track only numeric stage timings and derived order metadata. Emit one structured JSON log line per voice order when it reaches checkout or is abandoned, using `shop_id`, `asr_ms`, `llm_ms`, `tts_ms`, `detected_language`, `avg_confidence`, and `was_manually_edited`. Sum elapsed milliseconds per stage across the order's voice interactions, use null for unrun stages or unavailable language/confidence, and average validated confidence scores. Set the edit flag if the customer changes a suggested item, quantity, or modifier before checkout. Deduplicate log emission by order and exclude raw audio, transcripts, and credentials.

### Browser microphone and fallback

`frontend/src/components/VoiceMic/` implements a four-state permission flow. Display the one-line privacy notice directly beneath the mic button. “Voice is used only to take your order and is not saved.” Ask for microphone access on the first tap or press of **Hold to Speak**. Create or resume the `AudioContext` in that same user gesture, before awaiting permission, so iOS Safari can play the later TTS reply.

| State | Entry and behavior |
| --- | --- |
| `idle` | Initial state and while the prompt is pending. Leave the microphone untouched on page load. |
| `granted` | The browser returns a usable stream. Record only while the gesture is active. If the customer released during the prompt, release the stream and wait for a new press. |
| `denied` | The browser denies or blocks mic access. Immediately open the cached `TapFallbackMenu` with a friendly banner, such as “Microphone access is off. You can tap to order.” Retry on an explicit mic action. |
| `unsupported` | Required capture APIs or a compatible recording format are unavailable. Immediately open `TapFallbackMenu` with a friendly banner. |

Probe recording formats with `MediaRecorder.isTypeSupported`. Prefer `audio/webm;codecs=opus` on Android Chrome and `audio/mp4` on iOS Safari when supported. Send the recorded audio and its actual MIME type to FastAPI as `multipart/form-data`. Stop recording and release mic tracks on release, cancellation, or at 20 seconds. At the three-second voice API deadline or on connection loss, immediately show the cached icon-heavy `TapFallbackMenu` with a friendly banner and discard results from the abandoned attempt. Use the same fallback on `VOICE_DAILY_CAP_REACHED`. [WebKit MediaRecorder guidance](https://webkit.org/blog/11353/mediarecorder-api/)

## REST API contract

Use JSON unless indicated. Return errors with `code`, `message`, and `request_id`. Use 401 for missing or invalid sessions, 403 for forbidden role actions, 404 for inaccessible tenant or order IDs, 409 for state/version/idempotency conflicts, 422 for invalid input, and 429 for rate limits. Mutation retries send an `Idempotency-Key` for checkout, cash approval, and void. Bind keys to shop, actor or session, action, and request fingerprint. Equivalent retries return the original outcome. Reusing a key with a different body returns 409.

### `/api/admin/*`

| Method and path | Request and result |
| --- | --- |
| `POST /api/admin/auth/login` | Shop locator and email/phone plus password. Return an OTP challenge when configured or an access token and set the refresh cookie. |
| `POST /api/admin/auth/register` | Allowed origin and browser CSRF proof. Accept `shop_name`, `owner_name`, `email_or_phone`, `password`, and optional `seed_sample_menu` (default `true`). Limit to five attempts per IP per minute. Return `201` with the standard Owner session and generated Shop ID. Return `409` for a contact already used by an Owner. |
| `POST /api/admin/auth/otp` | Challenge ID and OTP. Return access token and set the refresh cookie. |
| `POST /api/admin/auth/refresh`, `POST /api/admin/auth/logout` | Rotate session credentials or revoke the refresh family and clear the cookie. |
| `GET /api/admin/auth/session` | Report the verified Owner identity and shop for the bearer access token. |
| `GET /api/admin/analytics` | Date range to revenue, order counts, and payment breakdown. |
| `GET /api/admin/menu`, `POST /api/admin/menu` | List menu entries or create an entry with labels, aliases, modifiers, and paise prices. |
| `PATCH /api/admin/menu/{item_id}`, `DELETE /api/admin/menu/{item_id}` | Edit or archive an entry without affecting historical item snapshots. |
| `GET /api/admin/staff`, `POST /api/admin/staff`, `PATCH /api/admin/staff/{user_id}` | List, create, or update roles, PINs, and enabled status. Never return credential material. |
| `POST /api/admin/devices`, `DELETE /api/admin/devices/{device_id}` | Enroll or revoke a shop-bound staff device. |
| `POST /api/admin/customer-qr` | Issue a signed customer entry URL for the authenticated Owner's shop. |
| `GET /api/admin/payment-settings`, `PUT /api/admin/payment-settings` | Read redacted provider configuration or replace it with write-only credentials. Razorpay requires `account_id`, `key_id`, `key_secret`, and `webhook_secret` for the shop. |
| `GET /api/admin/audit-logs`, `GET /api/admin/reconciliation` | Paginated audit entries and shift reconciliation for the authenticated shop. |
| `POST /api/admin/orders/{order_id}/void` | Owner void with order version and reason. Return the updated order. |

### `/api/pos/*`

| Method and path | Request and result |
| --- | --- |
| `POST /api/pos/auth/login`, `POST /api/pos/auth/logout` | Verify enrolled device and staff PIN to open a shop-bound session, or revoke the session on logout. |
| `POST /api/pos/auth/pair`, `GET /api/pos/auth/session` | Redeem a one-time enrollment code and bind to the shop that issued it, or read the device-bound staff session. Pairing checks `shop_id` when a client supplies it. |
| `GET /api/pos/auth/device` | Read only the shop ID and name bound to a valid device cookie, before staff sign-in. Reject missing, expired, or revoked pairings. |
| `GET /api/pos/queue` | Fulfillment queue snapshot and matching event cursor. Cashier also sees cash orders awaiting approval in a separate section. |
| `GET /api/pos/menu`, `PATCH /api/pos/menu/{item_id}/stock` | Cashier reads catalog availability or sets `in_stock`, returning the updated revision. |
| `POST /api/pos/orders/{order_id}/cash-approval` | Cashier confirms cash against the exact stored quote. Return paid order and token. |
| `PATCH /api/pos/orders/{order_id}/status` | Kitchen supplies `{status, version}` and advances a paid order one step. An immediate identical retry returns the same version. A stale version or skipped step returns 409. |
| `POST /api/pos/orders/{order_id}/void` | Cashier supplies version and reason. Return the updated order. |
| `POST /api/pos/demo/orders/{order_id}/simulate-credit` | Cashier initiates server-side signed mock delivery. Available only with the local mock payment provider. |

### `/api/order/*`

| Method and path | Request and result |
| --- | --- |
| `POST /api/order/session` | Signed shop and expiry, corresponding to the entry URL. Issue an anonymous session cookie. |
| `GET /api/order/session`, `DELETE /api/order/session` | Refresh a valid session's inactivity window or revoke the current anonymous session. |
| `GET /api/order/menu` | Return the shop's public active catalog with availability, revision, and cache validators. |
| `POST /api/order/voice/extract` | One `audio` part in `multipart/form-data`, up to 2 MiB and 20 seconds, with the recorder MIME type and an `Idempotency-Key`. Return a scoped `voice_request_id`, validated suggestions, detected language, confidence, and clarification flags. Return 429 `VOICE_DAILY_CAP_REACHED` or 504 `VOICE_TIMEOUT` for tap fallback. |
| `POST /api/order/voice/reply` | An admitted `voice_request_id` and the `check_order` template. An optional `order_id` must match the attached draft. Use the detected language and return WAV or text fallback. Repeat calls return text without generating a second audio reply. |
| `POST /api/order/orders/{order_id}/cancel-cash` | Authorized customer session cancels its pending cash request using the current order version and an idempotency key. |
| `POST /api/order/orders`, `PATCH /api/order/orders/{order_id}` | Store or revise own draft from validated line items and an optional `voice_request_id`. Return the server-calculated quote and version. |
| `POST /api/order/orders/{order_id}/checkout` | UPI or cash and expected quote version. Return awaiting-payment status and, for UPI, QR ID, display URL, amount, and UTC `expires_at`. |
| `GET /api/order/orders/{order_id}` | Own status, payment verification state, QR `expires_at` and `QR_EXPIRED` reason when applicable, and token once issued. |

### `/api/webhooks/*`

| Method and path | Request and result |
| --- | --- |
| `POST /api/webhooks/razorpay/{endpoint_key}` | Raw body and Razorpay signature/event headers. Verify before parsing. Acknowledge durably consumed, duplicate, or irrelevant verified events. Reject invalid signatures and allow retry on transient failure. |
| `POST /api/webhooks/mock/{endpoint_key}` | Local signed equivalent used by the simulator. Accept only in mock mode with isolated credentials. |

## WebSocket delivery and catch-up

Use `/ws/pos/queue` for the authenticated shop queue and `/ws/order/{order_id}` for the anonymous customer's own order. Check the exact allowlisted origin and verify device, session, and order ownership during upgrade. Recheck authorization before each batch and close the stream on expiry or revocation. Opening a socket does not extend the customer kiosk inactivity window.

Treat each `event_id` as an opaque string. Cursors bind the per-shop outbox position to the authenticated session, role, and order where applicable. Allocate positions under a tenant transaction lock and deliver only committed rows. `GET /api/pos/queue` returns the same cursor format with a consistent queue snapshot.

```json
{
  "event_id": "Zi3mRi9nieTOJnX-r1okWIzVcUkZPdMu",
  "type": "order.status_changed",
  "shop_id": "shop_1",
  "order_id": "ord_7",
  "order_version": 4,
  "occurred_at": "2026-11-29T09:00:00Z",
  "replayed": false,
  "data": {"status": "READY", "token_number": 12, "token_date": "2026-11-29"}
}
```

| Event | Audience and payload |
| --- | --- |
| `order.paid` | Staff queue and order owner. Status, token date, and token number. First appearance in the fulfillment queue. |
| `order.status_changed` | Order owner and, for issued tokens, staff queue. Status and token details if issued. `READY` triggers the customer alert. |
| `cash_approval.requested` | Cashier only. Order ID, quote version, and total paise. Adds to the separate approval queue. Remove approvals when the order settles or a `cash_approval.closed` event arrives. |
| `cash_approval.closed` | Cashier only. Order ID and terminal approval outcome, including a void before payment. |
| `menu.stock_changed` | Cashier only. Item ID, stock flag, and catalog revision. |
| `stream.snapshot` | Scoped queue or order view with a matching `last_event_id` watermark. Also used if a reconnect cursor has aged out. |
| `stream.checkpoint` | `last_event_id` of the captured watermark after replay. Clients can transition from reconnecting to live after applying it. |

On reconnect the client sends `?last_event_id=<cursor>` from the last applied event or checkpoint. The server captures a watermark and replays authorized rows through it, then polls the committed outbox for rows beyond it. The database bridges replay and live delivery across workers. For a new connection or a cursor more than 5,000 committed shop events behind, send a consistent snapshot and stream newer events. An authorized socket with an invalid or out-of-scope cursor closes with 4400. The client clears that cursor and requests a fresh snapshot.

The client deduplicates by event ID, applies order versions monotonically, and reconnects with backoff and jitter. Snapshot and replay update the display silently. Fresh `order.paid` and customer `READY` events can play a chime after a user enables sound, and both have visible alerts. Staff queue snapshots and order events include the saved item names, quantities, modifiers, and parcel flags. Cashier can print an itemized receipt, and Kitchen can print a preparation ticket from its paid queue. Thermal printing requires the printer's Bluetooth service and writable characteristic UUIDs. A browser-printable 58 mm preview is available when Bluetooth printing is unavailable.
