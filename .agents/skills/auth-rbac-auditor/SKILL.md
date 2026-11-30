---
name: auth-rbac-auditor
description: "Use ONLY when touching auth_rbac, login/logout, JWT or refresh cookies, Owner OTP/password, staff device/PIN lockout, customer HMAC QR signing, RBAC middleware, encrypted secrets, or audit logging. Do NOT use for login screen styling or Razorpay webhook verification."
---

# Auth and RBAC audit

1. Resolve the actor, shop, device, and session from verified credentials. Apply a centralized, default-deny RBAC matrix to routes, records, and WebSocket subscriptions.
   - `OWNER` has full administrative CRUD within their shop. Cash approval still requires an authenticated `CASHIER` principal.
   - `CASHIER` may read the operational queue and catalog. Mutations are limited to stock toggles, cash approvals, and voids.
   - `KITCHEN` may read the queue and perform fulfillment status transitions only.
   - `CUSTOMER` may access the public shop menu and their own anonymous session and orders within the signed `shop_id`.
2. Hash Owner passwords with Argon2 or bcrypt. Verify optional OTP before issuing sessions. Print Owner OTPs to the FastAPI console only in local development. Exclude OTP values from production logs and audit records. Use short-lived access JWTs and rotate the `HttpOnly`, `Secure`, `SameSite=Strict` refresh cookie. Revoke the refresh family after detected reuse or logout. Enforce CSRF protection for cookie-authenticated mutations. Parse comma-separated `ALLOWED_ORIGINS` from the repository-root `.env` in local development and from the runtime environment in production. Configure FastAPI `CORSMiddleware` with explicit scheme/host/port origins and reject `allow_origins=["*"]` with `allow_credentials=True`. Verify same-site HTTPS cookie behavior and reject origins outside the allowlist.
3. Require a shop-bound registered device plus a hashed 4-to-6-digit staff PIN. Persist the five-attempt lockout across reloads and restarts. Apply per-IP rate limits and return generic credential errors.
4. Verify signed customer QR shop and expiry server-side before issuing an anonymous cookie. Reset shared customer kiosk sessions after two minutes of inactivity and clear local order state.
5. Encrypt gateway secrets at rest using keys stored separately from the database. Keep secrets, PINs, and session material out of logs and responses. Commit only `.env.example` with placeholders and supply real secrets through ignored local configuration or production runtime injection. Append immutable audit entries for logins, price changes, cash approvals, and voids.
6. Verify role denial, cross-tenant resource access, expired or altered QR signatures, PIN lockout, and refresh rotation after relevant changes. Give the API and cookie contract to `$multi-ui-frontend-architect` before login UI work. Route Razorpay webhook verification to `$pricing-and-payment-guard`.
