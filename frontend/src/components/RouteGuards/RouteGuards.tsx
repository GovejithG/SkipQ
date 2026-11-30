import { useEffect, type ReactNode } from "react";
import { navigate } from "../../lib/navigation";

export type Role = "OWNER" | "CASHIER" | "KITCHEN" | "CUSTOMER";

export type GuardDecision = { state: "loading" | "allowed" | "denied" } | { state: "redirect"; path: string };

export function routeGuard(surface: "admin" | "pos" | "order", role: Role | null | undefined): GuardDecision {
  if (surface === "order") return { state: "allowed" };
  if (role === undefined) return { state: "loading" };
  if (role === null) return { state: "redirect", path: "/" + surface + "/login" };
  const allowed = surface === "admin" ? role === "OWNER" : role === "CASHIER" || role === "KITCHEN";
  return { state: allowed ? "allowed" : "denied" };
}

export function RouteGuard({ decision, children, signIn }: {
  decision: GuardDecision; children: ReactNode; signIn?: ReactNode;
}) {
  const destination = decision.state === "redirect" ? decision.path : undefined;
  useEffect(() => {
    if (destination) navigate(destination, true);
  }, [destination]);
  if (decision.state === "loading") return <p role="status" className="view-message">Checking your session…</p>;
  if (decision.state === "allowed") return children;
  if (decision.state === "redirect") return signIn ?? null;
  return <div className="view-message"><h1>Access unavailable</h1><p>Sign in with an account for this workspace.</p></div>;
}
