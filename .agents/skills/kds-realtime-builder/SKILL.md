---
name: kds-realtime-builder
description: "Use ONLY when touching kds_realtime, WebSocket rooms, last_event_id catch-up, Cashier/Kitchen queue updates, customer ready chimes, or Web Bluetooth thermal print hooks. Do NOT use for REST CRUD, auth logic, or static Owner analytics charts."
---

# Kitchen display and realtime

1. Use the existing auth contract to authorize room membership. Scope staff rooms by `shop_id` and customer rooms by `shop_id` and an order owned by the anonymous session. Apply the same scope to replay.
2. Publish the initial queue event only after the order and token are durably `PAID`. Persist events in the state-change transaction and deliver them after commit using the ordering contract in `docs/ARCHITECTURE.md`.
3. Reconnect with `last_event_id`, replay authorized events up to a captured watermark, then stream buffered live events beyond it. Deduplicate by event ID. If the cursor is too old, send a scoped snapshot and its matching cursor before resuming.
4. Support one-tap `PREPARING` and `READY` actions for permitted staff. Play the POS paid chime and the customer ready chime once per fresh transition, with visible alerts when audio is unavailable. Preserve the on-screen token and receipt when no Web Bluetooth printer is paired or printing fails.
5. Verify tenant and order isolation, replay/live handoff, stale cursors, reconnects, repeated events, and printer/audio fallback.
