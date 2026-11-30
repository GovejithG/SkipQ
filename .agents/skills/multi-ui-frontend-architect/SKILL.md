---
name: multi-ui-frontend-architect
description: "Use ONLY when touching the Admin, Pos, or Order pages, shared UI components outside VoiceMic, Tailwind styling, or React role route guards. Do NOT use for FastAPI endpoints, SQL queries, or audio-processing pipelines."
---

# Three-interface frontend

1. Build the interfaces in React, TypeScript, Vite, and Tailwind with independent route layouts. Mirror backend RBAC in route guards and actions, including the Kitchen-only view in POS. Apply the existing auth and cookie contract for login and session recovery.
2. For `/order/:shop_id?sig=...`, use a mobile-first, uncluttered, high-outdoor-contrast layout with thumb-zone Push-to-Talk, an icon-heavy cached tap menu, and visible token status. Integrate `VoiceMic` using its existing contract. Render the server-issued UPI QR and status in the checkout modal. Hide the QR at its server-issued `expires_at` and refresh the authoritative status.
   - Place the exact notice directly beneath the mic button as part of the VoiceMic integration. “Voice is used only to take your order and is not saved.”
   - Persist only the active `order_id` and `shop_id` in `localStorage` before a UPI app switch. On app return or reload, restore live payment/token status through the session-authorized API and reconnect the order WebSocket. Clear stale pointers on kiosk reset, shop mismatch, invalid session, inaccessible order, or terminal order status.
   - Use `TapFallbackMenu` with a friendly banner on the voice cap signal or other VoiceMic fallback state. Report changes to suggested items, quantities, or modifiers through the draft contract so the final voice-order log can record manual edits.
3. For `/pos/*`, use a dense split-screen live queue, one-tap stock toggles, a cash approval queue, void controls for Cashiers, and keyboard shortcuts that respect focused inputs. Give Kitchen its permitted fulfillment actions and the shared queue. Show a visual paid indicator alongside the chime.
4. For `/admin/*`, include revenue analytics, menu and price CRUD, staff and PIN management, payment settings, and an audit log table. Keep gateway credentials write-only in the UI.
5. Check deep links, role mismatches, keyboard and touch interactions, offline/expired states, and UPI app-switch recovery on Android Chrome and iOS Safari. Take login API and cookies from `$auth-rbac-auditor` and QR/payment state from `$pricing-and-payment-guard`.
