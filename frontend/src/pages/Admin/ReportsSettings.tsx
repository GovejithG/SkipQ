import { useEffect, useState } from "react";
import QRCode from "qrcode";
import { ApiError, errorText, rupees } from "../../lib/api";
import { ownerApi } from "./session";

type Sales = {
  total_paise?: number;
  paid_orders?: number;
  daily?: { date: string; total_paise: number }[];
};
type Reconciliation = { upi_paise?: number; cash_paise?: number; void_paise?: number };
type Gateway = { configured: boolean; provider: string; voice_provider?: string };
type Audit = { id: string; action: string; target_type: string; target_id: string | null; occurred_at: string; request_id: string };

function amount(value: number | undefined) { return typeof value === "number" ? rupees(value) : "Unavailable"; }

export function ReportsPanel() {
  const [sales, setSales] = useState<Sales | null | undefined>();
  const [shift, setShift] = useState<Reconciliation | null | undefined>();
  useEffect(() => {
    let ready = true;
    void ownerApi<Sales>("/api/admin/analytics").then((result) => { if (ready) setSales(result); })
      .catch(() => { if (ready) setSales(null); });
    void ownerApi<Reconciliation>("/api/admin/reconciliation").then((result) => { if (ready) setShift(result); })
      .catch(() => { if (ready) setShift(null); });
    return () => { ready = false; };
  }, []);
  const daily = Array.isArray(sales?.daily) ? sales.daily.filter((row) => Number.isFinite(row.total_paise)) : [];
  const maximum = Math.max(1, ...daily.map((row) => Math.abs(row.total_paise)));
  return <>
    <section aria-labelledby="sales-heading">
      <h2 id="sales-heading">Daily sales</h2>
      {sales === undefined ? <p role="status">Loading sales…</p> : sales === null
        ? <div className="data-surface panel"><p>Daily sales data isn’t available from this server.</p></div>
        : <>
          <dl className="metric-grid">
            <div className="data-surface panel"><dt>Total sales</dt><dd className="mono">{amount(sales.total_paise)}</dd></div>
            <div className="data-surface panel"><dt>Paid orders</dt><dd className="mono">{sales.paid_orders ?? "Unavailable"}</dd></div>
          </dl>
          {daily.length > 0 && <ul className="data-surface panel sales-bars" aria-label="Sales by day">
            {daily.map(({ date, total_paise }) => <li key={date}>
              <time className="mono">{date}</time><span className="sales-track" aria-hidden="true">
                <span style={{ width: Math.abs(total_paise) * 100 / maximum + "%" }} />
              </span><span className="mono">{rupees(total_paise)}</span>
            </li>)}
          </ul>}
        </>}
    </section>
    <section aria-labelledby="reconciliation-heading">
      <h2 id="reconciliation-heading">Shift reconciliation</h2>
      {shift === null && <p className="hint">This server hasn’t published the shift totals.</p>}
      <dl className="metric-grid">
        {([["UPI", shift?.upi_paise], ["Cash", shift?.cash_paise], ["Voids", shift?.void_paise]] as const).map(([title, value]) =>
          <div className="data-surface panel" key={title}><dt>{title}</dt><dd className="mono">{shift === undefined ? "Loading…" : amount(value)}</dd></div>
        )}
      </dl>
    </section>
  </>;
}

export function PaymentsPanel() {
  const [provider, setProvider] = useState<Gateway | null>(null);
  const [qr, setQr] = useState<{ link: string; image: string; exp: number } | null>(null);
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    let open = true;
    void ownerApi<Gateway>("/api/admin/payment-settings")
      .then((value) => { if (open) setProvider(value); })
      .catch((error) => { if (open) setNotice(errorText(error)); });
    return () => { open = false; };
  }, []);
  async function action(action: () => Promise<void>) {
    setBusy(true); setNotice("");
    try { await action(); }
    catch (error) { setNotice(errorText(error)); }
    finally { setBusy(false); }
  }
  return <>
    <dl className="metric-grid">
      <div className="data-surface panel"><dt>Payment provider</dt><dd>{provider?.provider ?? "Unavailable"}</dd>
        <p>{provider ? provider.configured ? "Gateway credentials configured" : "Gateway credentials not configured" : ""}</p></div>
      <div className="data-surface panel"><dt>Voice provider</dt><dd>{provider?.voice_provider ?? "Not reported"}</dd></div>
    </dl>
    <section className="data-surface panel">
      <h2>Gateway credentials</h2>
      <form className="fields" onSubmit={(event) => {
        event.preventDefault();
        const form = event.currentTarget;
        const values = Object.fromEntries(new FormData(form));
        void action(async () => {
          setProvider(await ownerApi<Gateway>("/api/admin/payment-settings", "PUT", values));
          form.reset(); setNotice("Gateway credentials saved.");
        });
      }}>
        <div className="form-cols">
          <label>Razorpay account ID<input name="account_id" required /></label>
          <label>Key ID<input name="key_id" required /></label>
        </div>
        <div className="form-cols">
          <label>Key secret<input name="key_secret" type="password" required autoComplete="new-password" /></label>
          <label>Webhook secret<input name="webhook_secret" type="password" required autoComplete="new-password" /></label>
        </div>
        <button className="button primary" disabled={busy}>Save gateway settings</button>
      </form>
    </section>
    <section className="data-surface panel">
      <div className="section-line"><h2>Customer entry QR</h2>
        <button className="button primary" disabled={busy} onClick={() => void action(async () => {
          const result = await ownerApi<{ url: string; exp: number }>("/api/admin/customer-qr", "POST", {});
          const link = new URL(result.url, location.origin).href;
          setQr({ link, exp: result.exp, image: await QRCode.toDataURL(link, { width: 260, margin: 2 }) });
        })}>Generate signed QR</button>
      </div>
      {qr && <div className="entry-qr">
        <img src={qr.image} alt="Signed customer ordering QR" width={240} height={240} />
        <div><p>Expires <time className="mono">{new Date(qr.exp * 1000).toLocaleString("en-IN")}</time></p>
          <div className="target-row">
            <a className="button secondary" href={qr.link} target="_blank" rel="noreferrer">Open customer menu</a>
            <button className="button secondary" onClick={() => void action(async () => {
              await navigator.clipboard.writeText(qr.link); setNotice("Signed link copied.");
            })}>Copy link</button>
          </div>
        </div>
      </div>}
    </section>
    {notice && <p role="status">{notice}</p>}
  </>;
}

const PAGE = 25;
export function AuditPanel() {
  const [rows, setRows] = useState<Audit[] | null>(null);
  const [offset, setOffset] = useState(0);
  const [notice, setNotice] = useState("");
  useEffect(() => {
    let open = true;
    setRows(null);
    setNotice("");
    void ownerApi<Audit[]>("/api/admin/audit-logs?limit=" + PAGE + "&offset=" + offset)
      .then((value) => { if (open) setRows(value); })
      .catch((error) => { if (open) setNotice(error instanceof ApiError ? error.message : "Couldn’t load the audit log."); });
    return () => { open = false; };
  }, [offset]);
  return <>
    <div className="data-surface table-scroll">
      <table><thead><tr><th>Time (IST)</th><th>Action</th><th>Resource</th><th>Request ID</th></tr></thead>
        <tbody>{rows?.map((row) => <tr key={row.id}>
          <td><time className="mono">{new Date(row.occurred_at).toLocaleString("en-IN", { timeZone: "Asia/Kolkata" })}</time></td>
          <td>{row.action.replaceAll("_", " ").toLowerCase()}</td>
          <td>{row.target_type} <span className="mono">{row.target_id}</span></td>
          <td className="mono">{row.request_id}</td>
        </tr>)}</tbody>
      </table>
      {rows?.length === 0 && <p className="empty-state">No audit entries on this page.</p>}
      {!rows && <p className="empty-state" role="status">{notice || "Loading audit entries…"}</p>}
    </div>
    <div className="target-row">
      <button className="button secondary" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE))}>Previous</button>
      <button className="button secondary" disabled={rows?.length !== PAGE} onClick={() => setOffset(offset + PAGE)}>Next</button>
    </div>
  </>;
}
