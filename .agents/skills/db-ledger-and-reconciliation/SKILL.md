---
name: db-ledger-and-reconciliation
description: "Use ONLY when explicitly invoked with $db-ledger-and-reconciliation for SQLAlchemy models, Alembic migrations, atomic daily token counters, or shift-end UPI/Cash/Void reconciliation. Do NOT use for standard API validation or non-schema business logic."
---

# Database and reconciliation

1. Model tenant keys with SQLAlchemy 2.0 and enforce same-shop foreign keys, unique constraints, and check constraints in Alembic. Enable foreign key checks on SQLite connections. Keep migrations compatible with SQLite and PostgreSQL and exercise them on a fresh and upgraded database.
2. Model `MenuItem.aliases` as a non-null SQLAlchemy JSON column containing a list of regional or dialect strings. Use a fresh empty list as the default and backfill existing rows to `[]` during migration. Keep the schema compatible with SQLite and PostgreSQL.
3. In the idempotent tea-shop seed, set Ginger Tea's aliases to `["adrak chai", "inji chaya", "shunti tea"]` and use `[]` for items without aliases. Verify the values round-trip as strings and resolve to the exact seeded shop's Ginger Tea `item_id`, including after reseeding.
4. Store all database timestamps in UTC. Key `DailyTokenCounter` by `shop_id` and the business date derived at allocation with `zoneinfo.ZoneInfo("Asia/Kolkata")`. Reset to `#1` at midnight IST for each shop. Include `tzdata` for platforms without system IANA time zone data. Allocate via a transactional upsert or equivalent atomic DB operation. Commit the increment with the paid transition, unique token assignment, and durable realtime event. A retry returns the existing token. Preserve issued numbers after a void.
5. Persist immutable financial records with integer paise. Reconcile captured UPI, approved cash, voids, and completed refunds by shop and shift. Show gross receipts, reversals, net totals, and unresolved provider discrepancies with source identifiers. Keep shift boundaries explicit in the shop's timezone.
6. Verify rollback, concurrent paid orders, repeated events, rollover on both sides of 18:30 UTC (midnight IST), and report consistency. Use separate DB connections for concurrency verification.
