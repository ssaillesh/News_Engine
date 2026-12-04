/**
 * Server-side access to the FastAPI backend. Never imported by client code:
 * HUB_WRITE_TOKEN must stay on the server.
 */
export const BACKEND = (process.env.BACKEND_URL ?? "http://127.0.0.1:8137").replace(/\/$/, "");

// BACKEND_URL is the API server's http(s) address, never a database URL. Error
// messages name only its scheme and host, so a misconfigured value that carries
// credentials (e.g. a postgresql:// connection string) is never shown to visitors.
export const BACKEND_OK = /^https?:\/\//i.test(BACKEND);
export const BACKEND_LABEL = (() => {
  try {
    const u = new URL(BACKEND);
    return `${u.protocol}//${u.host}`;
  } catch {
    return "an unparseable BACKEND_URL";
  }
})();

/** Headers that mark a request as coming from this site (and, optionally, a user). */
export function backendHeaders(userId?: number | null): Headers {
  const headers = new Headers({ accept: "application/json" });
  const token = process.env.HUB_WRITE_TOKEN;
  if (token) headers.set("x-hub-token", token);
  if (userId != null) headers.set("x-user-id", String(userId));
  return headers;
}

export type BackendUser = { id: number; email: string; name: string | null };

/**
 * POST JSON to one of the backend's /api/auth endpoints. Returns the status and
 * parsed body; status 0 means the backend could not be reached at all.
 */
export async function authCall(
  path: "signup" | "login",
  body: Record<string, unknown>,
): Promise<{ status: number; data: BackendUser | { detail?: unknown } | null }> {
  if (!BACKEND_OK) return { status: 0, data: null };
  const headers = backendHeaders();
  headers.set("content-type", "application/json");
  try {
    const res = await fetch(`${BACKEND}/api/auth/${path}`, {
      method: "POST",
      headers,
      body: JSON.stringify(body),
      cache: "no-store",
    });
    return { status: res.status, data: await res.json().catch(() => null) };
  } catch {
    return { status: 0, data: null };
  }
}
