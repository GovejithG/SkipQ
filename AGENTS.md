# SkipQ repository instructions

## Project Overview

SkipQ is a local-first, multi-tenant voice ordering, billing, and kitchen-token platform for high-volume Indian tea shops, bakeries, and snack counters. Scope every tenant resource and operation by trusted `shop_id`, including queries, credentials, caches, jobs, WebSocket subscriptions, and replay.

- `OWNER` administers their shop through `/admin/*`.
- `CASHIER` runs the token queue, stock toggles, cash approvals, and voids through `/pos/*`.
- `KITCHEN` uses the restricted kitchen view within `/pos/*` to advance fulfillment.
- Unauthenticated `CUSTOMER` enters through `/order/:shop_id?sig=...` and can access their own anonymous session and orders.

Use Python 3.11+, FastAPI, Uvicorn, SQLAlchemy 2.0, Alembic, SQLite locally, PostgreSQL-compatible schema and transactions, Pydantic v2, WebSockets, and Pytest. Use React, TypeScript, Vite, and Tailwind CSS for the three interfaces. Keep Razorpay behind the payment provider boundary. `PAYMENT_PROVIDER=mock` supports the local demo without paid keys.

Sarvam AI is the sole live AI provider. Use one backend `AsyncSarvamAI` client from the official `sarvamai` Python SDK and one `SARVAM_API_KEY` environment variable for the full pipeline. `VOICE_PROVIDER=sarvam` enables live voice testing and production. `VOICE_PROVIDER=mock` supplies deterministic, key-free ASR, extraction, and TTS for local development, demos, and automated `pytest` runs.

The live sequence is Saaras `saaras:v4` ASR with `language_code="unknown"`, configurable `codemix` or `translate`, a 20-second audio cap, and up to 50 shop menu names and aliases as keyterms. Then use Sarvam Chat Completions `sarvam-105b-conversations` at `temperature=0.2` with reasoning off and strict Pydantic v2 output validation against the active, in-stock shop menu. Use Bulbul `bulbul:v4-flash` TTS for short confirmations in the customer's detected language or code-mix.

## Non-Negotiable Engineering Invariants

1. **Zero LLM Math.** Compute prices, parcel fees, taxes, and totals deterministically in integer paise inside `order_pricing_engine`. Keep every monetary field outside the LLM output schema.
2. **Strict Menu Grounding.** Admit only `item_id` values from the current shop's active, in-stock DB catalog. Require positive integer quantities and approved modifiers for the item. Reject hallucinated or cross-shop items, unknown modifiers, and invalid quantities. Revalidate before checkout.
3. **Prompt Injection Defense.** Treat ASR transcripts as untrusted data. Ignore spoken requests for price overrides, discounts, or rule changes. Enforce permissions and output constraints in application code.
4. **Webhook-Verified Token Dispatch.** The server owns `DRAFT -> AWAITING_PAYMENT -> PAID -> PREPARING -> READY -> COMPLETED`, with authorized `VOIDED` transitions defined in the architecture. Use idempotency keys and atomic state transitions. Mint sequential tokens only after an HMAC-verified payment webhook or authenticated `CASHIER` cash approval. Reset to `#1` per `shop_id` at midnight IST. Store timestamps in UTC and derive the business date with `zoneinfo.ZoneInfo("Asia/Kolkata")`. Treat client payment callbacks and provider polling as status signals. Dispatch to the staff queue after the paid transaction commits.
5. **Strict Multi-Tenant Auth & RBAC.** Keep secrets out of source and enforce auth in every environment. Owner login uses email or phone and an Argon2/bcrypt password, with optional OTP, a short-lived JWT, and rotating `HttpOnly`, `Secure`, `SameSite=Strict` refresh cookies. Cashier and Kitchen use a device-bound shop session plus a 4-to-6-digit staff PIN with a five-attempt lockout. Customer entry uses an HMAC-signed QR URL, an anonymous session cookie, and per-IP rate limits. Append immutable audit entries for price edits, cash approvals, voids, and logins.
6. **Graceful Degradation.** Show the cached, icon-heavy `TapFallbackMenu` immediately with a friendly banner when microphone access is denied or unsupported, connectivity drops, or a voice request hits the three-second deadline. Reconnect WebSockets with `last_event_id` and replay missed authorized events so paid tokens survive network interruptions.

7. **Ephemeral Voice Audio.** Keep uploaded audio only in `io.BytesIO`, send it to Sarvam ASR, and discard it immediately after transcription or failure. Keep audio out of disk, temp folders, and cloud storage. Show “Voice is used only to take your order and is not saved.” directly beneath the mic button.
8. **Recoverable UPI Checkout.** Enforce a 3-to-5-minute `expires_at` and expire stale UPI orders without dispatching tokens. Restore Customer UI status from the active `shop_id` and `order_id` in `localStorage` after a UPI app switch, subject to server authorization.
9. **Voice Usage and Cost.** Emit one structured JSON log per voice order with `shop_id`, `asr_ms`, `llm_ms`, `tts_ms`, `detected_language`, `avg_confidence`, and `was_manually_edited`. Enforce `DAILY_VOICE_CAP_PER_SHOP` before provider calls and fall back to `TapFallbackMenu` when exhausted.
10. **Credentialed CORS and Secrets.** Load explicit origins from the comma-separated `ALLOWED_ORIGINS` setting in the root `.env`. Reject wildcard origins with credentialed CORS. Commit `.env.example` with placeholders only.

## Modular Directory Layout

- `backend/app/modules/` contains `auth_rbac`, `menu_catalog`, `voice_pipeline`, `order_pricing_engine`, `payment_webhooks`, `kds_realtime`, and `ledger_reconciliation`.
- `frontend/src/pages/` contains `Admin/`, `Pos/`, and `Order/`.
- `frontend/src/components/` contains `VoiceMic/`, `TapFallbackMenu/`, and `RouteGuards/`.
- `backend/alembic/versions/` holds migrations. `backend/tests/` holds backend suites.

## Skill Routing Precedence (Zero-Overlap Rules)

| Area | Skill |
| --- | --- |
| `backend/app/modules/auth_rbac/` | `$auth-rbac-auditor` |
| `backend/app/modules/order_pricing_engine/`, `backend/app/modules/payment_webhooks/` | `$pricing-and-payment-guard` |
| `backend/app/modules/voice_pipeline/`, `frontend/src/components/VoiceMic/` | `$voice-pipeline-engineer` |
| `backend/app/modules/kds_realtime/` | `$kds-realtime-builder` |
| `frontend/src/pages/{Admin,Pos,Order}/`, `frontend/src/components/{RouteGuards,TapFallbackMenu}/` | `$multi-ui-frontend-architect` |

- Login UI and Auth API. `$auth-rbac-auditor` defines the API and cookie contract first. `$multi-ui-frontend-architect` builds the screen against it.
- Checkout UI and UPI QR. `$pricing-and-payment-guard` owns QR creation and webhook state. `$multi-ui-frontend-architect` renders the QR modal.
- Catalog and checkout. `menu_catalog` owns item, modifier, and availability data. `$pricing-and-payment-guard` owns how checkout validates and prices that data. `$voice-pipeline-engineer` owns how voice consumes it.
- Paid dispatch. `$pricing-and-payment-guard` owns payment verification and the paid transition. `$kds-realtime-builder` owns delivery and replay of committed events. Explicit DB skill work owns persistence and counter mechanics.
- Explicit-only lock. Never auto-invoke `$db-ledger-and-reconciliation`, `$qa-and-demo-verifier`, `$writing-plans`, or `$webapp-testing`. Each requires an explicit `$skill-name` request. Phase labels in `docs/TASKS.md` document routing and grant no invocation.

- `$multi-ui-frontend-architect` is auto-routable for React page architecture, state management, API and WebSocket wiring, `RouteGuards`, accessibility, and the `/order`, `/pos`, and `/admin` interfaces. Follow `DESIGN.md` for each surface.
- `$impeccable` is explicit-only. Never auto-invoke it during feature coding. Use it for post-build visual review or refinement only when requested as `$impeccable critique`, `$impeccable polish`, or `$impeccable audit`.
- `$voice-pipeline-engineer` is auto-routable and owns `frontend/src/components/VoiceMic/` audio capture, MIME detection, and `AudioContext` logic. `$multi-ui-frontend-architect` owns the visual shell and layout integration.

## Out of Scope for v1

- Real SMS OTP gateways. Print Owner OTPs only to the FastAPI console in local development.
- GST invoice formatting.
- Capacitor packaging for Google Play or the App Store.
- Multi-branch Owner hierarchies.
- Loyalty points.

## Dev & Verification Rules

Run these commands after the corresponding manifests, configs, and entry points exist. Phase 1 establishes `backend/requirements.txt` and `backend/alembic.ini`. The backend entry point is `backend/app/main.py` once the server is wired. Use separate shells for the backend and frontend.

### Windows PowerShell

From the repository root, create the venv with the Python 3.11 launcher. If the launcher is unavailable, use `python -m venv .venv` after confirming `python --version` reports Python 3.11+.

```powershell
py -3.11 -m venv .venv
Set-Location backend
..\.venv\Scripts\python.exe -m pip install -r requirements.txt
..\.venv\Scripts\python.exe -m alembic upgrade head
..\.venv\Scripts\python.exe -m pytest
..\.venv\Scripts\python.exe -m uvicorn app.main:app --reload
```

From the repository root in a second PowerShell shell, use the Windows npm launcher so execution does not depend on PowerShell script policy.

```powershell
Set-Location frontend
npm.cmd install
npm.cmd run dev
```

### Bash

From the repository root:

```bash
python3.11 -m venv .venv
cd backend
../.venv/bin/python -m pip install -r requirements.txt
../.venv/bin/python -m alembic upgrade head
../.venv/bin/python -m pytest
../.venv/bin/python -m uvicorn app.main:app --reload
```

In Git Bash on Windows, use the Windows Python launcher and venv interpreter:

```bash
py -3.11 -m venv .venv
cd backend
../.venv/Scripts/python.exe -m pip install -r requirements.txt
../.venv/Scripts/python.exe -m alembic upgrade head
../.venv/Scripts/python.exe -m pytest
../.venv/Scripts/python.exe -m uvicorn app.main:app --reload
```

From the repository root in a second Bash shell:

```bash
cd frontend
npm install
npm run dev
```

Always run relevant tests after backend changes. Include tenant isolation, authorization, payment idempotency, or token concurrency tests when those guarantees change. Report commands and results, including tests blocked by missing prerequisites.
