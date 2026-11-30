import { useEffect, useRef, useState, type FormEvent } from "react";
import { RouteGuard, routeGuard } from "../../components/RouteGuards/RouteGuards";
import { errorText, issue } from "../../lib/api";
import { navigate } from "../../lib/navigation";
import { CatalogPanel, StaffPanel } from "./CatalogStaff";
import { AuditPanel, PaymentsPanel, ReportsPanel } from "./ReportsSettings";
import { acceptOwner, endOwner, restoreOwner, type OwnerSession } from "./session";

const sections = [
  ["", "Overview"], ["/menu", "Menu & aliases"], ["/staff", "Staff & devices"],
  ["/settings", "Providers & QR"], ["/audit", "Audit log"],
] as const;

function OwnerSignIn({ onSignIn }: { onSignIn: (session: OwnerSession, registered: boolean) => void }) {
  const [registering, setRegistering] = useState(false);
  const [challenge, setChallenge] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const fields = Object.fromEntries(new FormData(form));
    setBusy(true);
    setNotice("");
    try {
      const result = registering
        ? await issue<OwnerSession>("/api/admin/auth/register", "POST", {
            ...fields, seed_sample_menu: fields.seed_sample_menu === "on",
          })
        : challenge
        ? await issue<OwnerSession>("/api/admin/auth/otp", "POST", { ...fields, challenge_id: challenge })
        : await issue<OwnerSession | { challenge_id: string }>("/api/admin/auth/login", "POST", fields);
      form.reset();
      if ("challenge_id" in result) setChallenge(result.challenge_id);
      else onSignIn(acceptOwner(result), registering);
    } catch (error) { setNotice(errorText(error)); }
    finally { setBusy(false); }
  }
  function switchForm() {
    setNotice("");
    setRegistering(!registering);
  }
  return <section className="auth-panel">
    <div className="brand"><strong>Skip<span>Q</span></strong><span>Owner workspace</span></div>
    <h1>{registering ? "Register a new shop" : challenge ? "Verify your code" : "Owner sign-in"}</h1>
    <form className="fields" key={registering ? "register" : challenge ? "otp" : "password"}
      onSubmit={(event) => void submit(event)}>
      {registering ? <>
        <label>Shop Name<input name="shop_name" autoComplete="organization" required maxLength={160} /></label>
        <label>Owner Name<input name="owner_name" autoComplete="name" required maxLength={160} /></label>
        <label>Email or Phone<input name="email_or_phone" autoComplete="username" required maxLength={320} /></label>
        <label>Password
          <input name="password" type="password" autoComplete="new-password" aria-describedby="owner-password-hint"
            required minLength={12} maxLength={128} />
        </label>
        <p id="owner-password-hint" className="hint">Use 12–128 characters, including a letter and a number or symbol.</p>
        <label className="checkbox"><input name="seed_sample_menu" type="checkbox" defaultChecked />Start with a sample tea-shop menu</label>
      </> : challenge
        ? <label>One-time code<input name="code" autoComplete="one-time-code" inputMode="numeric" pattern="[0-9]{6}" maxLength={6} required /></label>
        : <>
          <label>Shop ID<input name="shop_id" required /></label>
          <label>Email or phone<input name="identifier" autoComplete="username" required /></label>
          <label>Password<input name="password" type="password" autoComplete="current-password" required /></label>
        </>}
      <button className="button primary" disabled={busy}>{registering ? (busy ? "Registering…" : "Register shop")
        : busy ? "Checking…" : challenge ? "Verify" : "Sign in"}</button>
    </form>
    {challenge ? <button className="button secondary" disabled={busy} onClick={() => { setChallenge(""); setNotice(""); }}>Back to sign-in</button>
      : <button type="button" className="auth-toggle" disabled={busy} onClick={switchForm}>
        {registering ? "Already have a shop? Sign in" : "New to SkipQ? Register your shop"}
      </button>}
    {notice && <p className="inline-alert amber" role="alert">{notice}</p>}
  </section>;
}

export default function AdminPage({ path }: { path: string }) {
  const [session, setSession] = useState<OwnerSession | null | undefined>();
  const [notice, setNotice] = useState("");
  const returnPath = useRef(path === "/admin/login" ? "/admin" : path);
  const current = sections.find(([suffix]) => "/admin" + suffix === path) ?? sections[0];
  useEffect(() => {
    if (path !== "/admin/login") returnPath.current = path;
  }, [path]);
  useEffect(() => {
    let live = true;
    const ended = () => setSession(null);
    window.addEventListener("skipq-owner-ended", ended);
    void restoreOwner().then((value) => {
      if (!live) return;
      setSession(value);
      if (value.role === "OWNER" && location.pathname === "/admin/login") navigate("/admin", true);
    }).catch(() => { if (live) setSession(null); });
    return () => { live = false; window.removeEventListener("skipq-owner-ended", ended); };
  }, []);
  async function logout() {
    try {
      await issue("/api/admin/auth/logout", "POST");
      endOwner();
    } catch (error) { setNotice(errorText(error)); }
  }
  const role = session === undefined ? undefined : session?.role ?? null;

  return <div className="surface admin">
    <RouteGuard decision={routeGuard("admin", role)} signIn={<OwnerSignIn onSignIn={(value, registered) => {
      setSession(value);
      if (value.role === "OWNER") navigate(registered ? "/admin" : returnPath.current, true);
    }} />}>
      <div className="admin-layout">
        <aside className="admin-nav">
          <div className="brand"><strong>Skip<span>Q</span></strong><span>Owner workspace</span></div>
          <nav aria-label="Owner pages">
            {sections.map(([suffix, text]) => <a key={suffix} href={"/admin" + suffix}
              aria-current={current[0] === suffix ? "page" : undefined} onClick={(event) => {
                if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
                event.preventDefault(); navigate("/admin" + suffix);
              }}>{text}</a>)}
          </nav>
          <button className="button secondary" onClick={() => void logout()}>Sign out</button>
        </aside>
        <main className="admin-main">
          <header className="admin-heading">
            <h1>{current[1]}</h1>
            {session && <p>Shop ID <strong className="mono">{session.shop_id}</strong></p>}
          </header>
          {notice && <p className="inline-alert amber" role="alert">{notice}</p>}
          {current[0] === "" && <ReportsPanel />}
          {current[0] === "/menu" && <CatalogPanel />}
          {current[0] === "/staff" && <StaffPanel />}
          {current[0] === "/settings" && <PaymentsPanel />}
          {current[0] === "/audit" && <AuditPanel />}
        </main>
      </div>
    </RouteGuard>
  </div>;
}
