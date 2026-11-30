import { useEffect, useState } from "react";
import Modal from "../../components/Modal";
import PinInput from "../../components/PinInput";
import { itemName } from "../../components/TapFallbackMenu/TapFallbackMenu";
import { errorText, rupees } from "../../lib/api";
import { UNCATEGORIZED, type Catalog, type MenuItem } from "../../lib/menu";
import { ownerApi } from "./session";

function paise(value: FormDataEntryValue | null) {
  const text = String(value ?? "").trim();
  if (!/^\d{1,5}(\.\d{1,2})?$/.test(text)) throw new Error("Enter rupees with up to two decimal places.");
  const [whole, fraction = ""] = text.split(".");
  return Number(whole) * 100 + Number(fraction.padEnd(2, "0"));
}
function terms(value: FormDataEntryValue | null) {
  return [...new Set(String(value ?? "").split(/[,\n]/).map((term) => term.trim()).filter(Boolean))];
}

export function CatalogPanel() {
  const [catalog, setCatalog] = useState<Catalog | null>(null);
  const [editing, setEditing] = useState<MenuItem | "new" | null>(null);
  const [addingCategory, setAddingCategory] = useState(false);
  const [archive, setArchive] = useState<MenuItem | null>(null);
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  async function load() {
    try { setCatalog(await ownerApi<Catalog>("/api/admin/menu")); }
    catch (error) { setNotice(errorText(error)); }
  }
  useEffect(() => { void load(); }, []);
  async function change(action: () => Promise<unknown>, message: string) {
    setBusy(true);
    setNotice("");
    try {
      await action(); setEditing(null); setArchive(null); setAddingCategory(false); setNotice(message); await load();
    } catch (error) { setNotice(error instanceof Error ? error.message : errorText(error)); }
    finally { setBusy(false); }
  }
  const selected = editing && editing !== "new" ? editing : null;
  const categories = catalog?.categories ?? [];
  return <>
    <div className="section-line"><h2>Catalog</h2><div className="target-row">
      <button className="button secondary" onClick={() => { setNotice(""); setAddingCategory(true); }}>Add category</button>
      <button className="button primary" onClick={() => setEditing("new")}>Add item</button>
    </div></div>
    <div className="data-surface table-scroll">
      <table><thead><tr><th>Item</th><th>Category</th><th>Dialect aliases</th><th>Base</th><th>Parcel</th><th>Status</th><th>Actions</th></tr></thead>
        <tbody>{catalog?.items.map((item) => <tr key={item.item_id}>
          <td><strong>{itemName(item)}</strong></td>
          <td>{categories.find(({ id }) => id === item.category)?.name ?? UNCATEGORIZED.name}</td>
          <td>{item.aliases.join(", ") || "—"}</td>
          <td className="mono">{rupees(item.unit_price_paise)}</td><td className="mono">{rupees(item.parcel_price_paise)}</td>
          <td>{!item.active ? "Archived" : item.in_stock ? "In stock" : "Sold out"}</td>
          <td><div className="target-row">
            <button className="button secondary" onClick={() => setEditing(item)}>Edit</button>
            {item.active && <button className="button secondary" onClick={() => setArchive(item)}>Archive</button>}
          </div></td>
        </tr>)}</tbody>
      </table>
      {!catalog && !notice && <p className="empty-state">Loading the catalog…</p>}
      {catalog?.items.length === 0 && <p className="empty-state">No menu items yet.</p>}
    </div>
    {notice && !editing && !archive && !addingCategory && <p role="status">{notice}</p>}
    {addingCategory && <Modal title="Add category" onClose={() => setAddingCategory(false)}>
      <form className="fields" onSubmit={(event) => {
        event.preventDefault();
        const name = String(new FormData(event.currentTarget).get("name") ?? "").trim();
        void change(() => ownerApi("/api/admin/menu/categories", "POST", { name }), "Category added.");
      }}>
        <label>Category name<input name="name" required maxLength={64} /></label>
        {notice && <p className="inline-alert amber" role="alert">{notice}</p>}
        <button className="button primary" disabled={busy}>Save category</button>
      </form>
    </Modal>}
    {editing && <Modal title={selected ? "Edit menu item" : "Add menu item"} onClose={() => setEditing(null)}>
      <form className="fields" onSubmit={(event) => {
        event.preventDefault();
        const form = new FormData(event.currentTarget);
        void change(() => {
          const title = String(form.get("title") ?? "").trim();
          if (!title) throw new Error("Enter an item name.");
          return ownerApi(selected ? "/api/admin/menu/" + selected.item_id : "/api/admin/menu", selected ? "PATCH" : "POST", {
            labels: { ...selected?.labels, "en-IN": title }, aliases: terms(form.get("aliases")), modifiers: terms(form.get("modifiers")),
            category: form.get("category"),
            unit_price_paise: paise(form.get("price")), parcel_price_paise: paise(form.get("parcel")),
            tax_bps: Number(form.get("tax")), active: form.get("active") === "on",
            in_stock: selected?.in_stock ?? true,
          });
        }, "Menu item saved.");
      }}>
        <label>Item name<input name="title" required maxLength={160} defaultValue={selected ? itemName(selected) : ""} /></label>
        <label>Category<select name="category" defaultValue={selected?.category ?? UNCATEGORIZED.id}>
          <option value={UNCATEGORIZED.id}>{UNCATEGORIZED.name}</option>
          {categories.map(({ id, name }) => <option key={id} value={id}>{name}</option>)}
        </select></label>
        <div className="form-cols">
          <label>Base price (₹)<input name="price" required type="number" min="0" max="10000" step="0.01" className="mono" defaultValue={selected ? selected.unit_price_paise / 100 : ""} /></label>
          <label>Parcel fee (₹)<input name="parcel" required type="number" min="0" max="10000" step="0.01" className="mono" defaultValue={(selected?.parcel_price_paise ?? 0) / 100} /></label>
        </div>
        <label>Dialect aliases<textarea name="aliases" defaultValue={selected?.aliases.join("\n")} placeholder="One per line" /></label>
        <label>Allowed modifiers<textarea name="modifiers" defaultValue={selected?.modifiers.join("\n")} placeholder="One per line" /></label>
        <label>Tax (basis points)<input name="tax" required type="number" min="0" max="10000" defaultValue={selected?.tax_bps ?? 0} /></label>
        <label className="checkbox"><input name="active" type="checkbox" defaultChecked={selected?.active ?? true} />Active</label>
        {notice && <p className="inline-alert amber" role="alert">{notice}</p>}
        <button className="button primary" disabled={busy}>Save item</button>
      </form>
    </Modal>}
    {archive && <Modal title="Archive menu item" onClose={() => setArchive(null)}>
      <p>{itemName(archive)} will disappear from the customer menu.</p>
      {notice && <p className="inline-alert amber" role="alert">{notice}</p>}
      <button className="button primary" disabled={busy} onClick={() => void change(
        () => ownerApi("/api/admin/menu/" + archive.item_id, "DELETE"), "Menu item archived.")}>Archive item</button>
    </Modal>}
  </>;
}

type StaffRow = { id: string; role: "CASHIER" | "KITCHEN"; enabled: boolean };
type Enrollment = { device_id: string; enrollment_code: string; expires_at: string };

export function StaffPanel() {
  const [staff, setStaff] = useState<StaffRow[]>([]);
  const [edit, setEdit] = useState<StaffRow | "new" | null>(null);
  const [pair, setPair] = useState<Enrollment | null>(null);
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  async function load() {
    try { setStaff(await ownerApi<StaffRow[]>("/api/admin/staff")); }
    catch (error) { setNotice(errorText(error)); }
  }
  useEffect(() => { void load(); }, []);
  async function change(action: () => Promise<unknown>, message: string) {
    setBusy(true); setNotice("");
    try { await action(); setEdit(null); setNotice(message); await load(); }
    catch (error) { setNotice(errorText(error)); }
    finally { setBusy(false); }
  }
  return <>
    <div className="section-line"><h2>Staff access</h2><button className="button primary" onClick={() => setEdit("new")}>Add staff</button></div>
    <div className="data-surface table-scroll">
      <table><thead><tr><th>Staff ID</th><th>Role</th><th>Status</th><th>Actions</th></tr></thead>
        <tbody>{staff.map((row) => <tr key={row.id}>
          <td className="mono">{row.id}</td><td>{row.role}</td><td>{row.enabled ? "Enabled" : "Disabled"}</td>
          <td><div className="target-row">
            <button className="button secondary" onClick={() => setEdit(row)}>Reset PIN</button>
            <button className="button secondary" disabled={busy} onClick={() => void change(
              () => ownerApi("/api/admin/staff/" + row.id, "PATCH", { enabled: !row.enabled }), "Staff access updated.")}>
              {row.enabled ? "Disable" : "Enable"}
            </button>
          </div></td>
        </tr>)}</tbody>
      </table>
      {!staff.length && <p className="empty-state">No staff accounts to display.</p>}
    </div>
    <div className="section-line"><h2>Counter devices</h2><button className="button primary" disabled={busy} onClick={() => void change(async () => {
      setPair(await ownerApi<Enrollment>("/api/admin/devices", "POST"));
    }, "Pairing code ready.")}>Enroll device</button></div>
    {pair && <div className="data-surface panel">
      <p>Paste this one-time enrollment code into <strong>Pair a new device</strong> on the POS.</p>
      <p className="mono break-word">{pair.enrollment_code}</p>
      <p>Device ID for revoking access <span className="mono">{pair.device_id}</span></p>
      <p>Expires <time className="mono">{new Date(pair.expires_at).toLocaleString("en-IN")}</time></p>
    </div>}
    <form className="fields data-surface panel" onSubmit={(event) => {
      event.preventDefault();
      const form = event.currentTarget;
      const id = String(new FormData(form).get("device_id") ?? "").trim();
      void change(async () => {
        await ownerApi("/api/admin/devices/" + encodeURIComponent(id), "DELETE");
        if (pair?.device_id === id) setPair(null);
        form.reset();
      }, "Device revoked.");
    }}>
      <label>Device ID to revoke<input name="device_id" required className="mono" /></label>
      <button className="button secondary" disabled={busy}>Revoke device</button>
    </form>
    {notice && !edit && <p role="status">{notice}</p>}
    {edit && <Modal title={edit === "new" ? "Add staff account" : "Reset staff PIN"} onClose={() => setEdit(null)}>
      <form className="fields" onSubmit={(event) => {
        event.preventDefault();
        const values = Object.fromEntries(new FormData(event.currentTarget));
        void change(() => edit === "new" ? ownerApi("/api/admin/staff", "POST", values)
          : ownerApi("/api/admin/staff/" + edit.id, "PATCH", values), "Staff account saved.");
      }}>
        {edit === "new" && <label>Role<select name="role"><option value="CASHIER">Cashier</option><option value="KITCHEN">Kitchen</option></select></label>}
        <PinInput label="New PIN" />
        {notice && <p role="alert" className="inline-alert amber">{notice}</p>}
        <button className="button primary" disabled={busy}>Save PIN</button>
      </form>
    </Modal>}
  </>;
}
