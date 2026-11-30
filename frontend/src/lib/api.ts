export class ApiError extends Error {
  constructor(readonly status: number, message: string, readonly code?: string) {
    super(message);
  }
}

export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  const method = init.method ?? "GET";
  if (method !== "GET" && method !== "HEAD") headers.set("X-SkipQ-CSRF", "1");
  if (typeof init.body === "string") headers.set("Content-Type", "application/json");
  const response = await fetch(path, { ...init, headers, credentials: "include" });
  if (!response.ok) {
    const body = await response.json().catch(() => null) as { code?: string; message?: string } | null;
    throw new ApiError(response.status, body?.message ?? "The server could not complete the request.", body?.code);
  }
  return (response.status === 204 ? undefined : await response.json()) as T;
}

export function issue<T>(path: string, method: string, value?: unknown, key?: string) {
  return api<T>(path, {
    method, body: value === undefined ? undefined : JSON.stringify(value),
    headers: key ? { "Idempotency-Key": key } : undefined,
  });
}

export function errorText(error: unknown): string {
  return error instanceof ApiError ? error.message : "Check your connection and try again.";
}

export function rupees(paise: number): string {
  return new Intl.NumberFormat("en-IN", {
    style: "currency", currency: "INR", minimumFractionDigits: paise % 100 ? 2 : 0,
  }).format(paise / 100);
}

export function tokenLabel(token: number | null | undefined): string {
  return token == null ? "Pending" : "#" + String(token).padStart(3, "0");
}
