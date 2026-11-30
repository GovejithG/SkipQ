import { lazy, Suspense } from "react";
import { usePath } from "./lib/navigation";

const AdminPage = lazy(() => import("./pages/Admin/AdminPage"));
const PosPage = lazy(() => import("./pages/Pos/PosPage"));
const CustomerPage = lazy(() => import("./pages/Order/CustomerPage"));
const VoicePreview = import.meta.env.DEV ? lazy(() => import("./VoicePreview")) : null;
const RealtimePreview = import.meta.env.DEV ? lazy(() => import("./RealtimePreview")) : null;

export default function App() {
  const path = usePath().replace(/\/+$/, "") || "/";
  const order = /^\/order\/([a-zA-Z0-9_-]{1,32})$/.exec(path);
  const voicePreview = /^\/voice-preview\/([a-zA-Z0-9_-]{1,32})$/.exec(path);
  const realtimePreview = /^\/realtime-preview\/(?:pos|order\/([a-zA-Z0-9_-]{1,32}))$/.exec(path);
  return <Suspense fallback={<p role="status" className="view-message">Opening SkipQ…</p>}>
    {order ? <CustomerPage key={order[1]} shop={order[1]} />
      : /^\/admin(?:\/|$)/.test(path) ? <AdminPage path={path} />
      : /^\/pos(?:\/|$)/.test(path) ? <PosPage />
      : VoicePreview && voicePreview ? <VoicePreview shop={voicePreview[1]} />
      : RealtimePreview && realtimePreview ? <RealtimePreview orderId={realtimePreview[1]} />
      : <main className="surface customer landing">
        <div className="brand"><strong>Skip<span>Q</span></strong><span>Tea counter ordering</span></div>
        <h1>{path === "/" ? "Welcome to the counter" : "This order link is incomplete"}</h1>
        <p>Customers can scan the shop’s signed ordering QR.</p>
        <div className="target-row">
          <a href="/pos" className="button primary">Staff POS</a>
          <a href="/admin" className="button secondary">Owner workspace</a>
        </div>
      </main>}
  </Suspense>;
}
