import { api, ApiError, issue } from "../../lib/api";
import type { Role } from "../../components/RouteGuards/RouteGuards";

export type OwnerSession = { access_token: string; role: Role; shop_id: string };
let token: string | undefined;
let refreshInFlight: Promise<OwnerSession> | undefined;

export function acceptOwner(session: OwnerSession) {
  token = session.role === "OWNER" ? session.access_token : undefined;
  return session;
}

export function endOwner() {
  token = undefined;
  window.dispatchEvent(new Event("skipq-owner-ended"));
}

export function restoreOwner(): Promise<OwnerSession> {
  if (refreshInFlight) return refreshInFlight;
  const refresh = () => issue<OwnerSession>("/api/admin/auth/refresh", "POST").then(acceptOwner);
  const request = async () => navigator.locks ? await navigator.locks.request("skipq-owner-refresh", refresh) : refresh();
  refreshInFlight = request()
    .finally(() => { refreshInFlight = undefined; });
  return refreshInFlight;
}

export async function ownerApi<T>(path: string, method = "GET", body?: unknown): Promise<T> {
  const previous = token;
  const request = () => api<T>(path, {
    method, body: body === undefined ? undefined : JSON.stringify(body),
    headers: token ? { Authorization: "Bearer " + token } : undefined,
  });
  try { return await request(); }
  catch (error) {
    if (!(error instanceof ApiError) || error.status !== 401) throw error;
  }
  try {
    if (!token || previous === token) {
      if ((await restoreOwner()).role !== "OWNER") throw new ApiError(403, "Owner session required.");
    }
    return await request();
  } catch (error) {
    if (error instanceof ApiError && [401, 403].includes(error.status)) endOwner();
    throw error;
  }
}
