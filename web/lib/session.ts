/**
 * Sign-in sessions. With AUTH_SECRET set, every page and /api call needs a
 * session cookie: "v1.<user id>.<expiry>.<signature>", signed with HMAC-SHA256
 * under AUTH_SECRET. Pages check it here without a round trip to the API, and
 * the /api proxy passes the user id on to the API with the shared hub token.
 * Changing AUTH_SECRET signs everyone out.
 *
 * Without AUTH_SECRET the site is open and single-user (local development).
 */
export const SESSION_COOKIE = "hub_session";
export const SESSION_MAX_AGE = 60 * 60 * 24 * 30; // 30 days

const encoder = new TextEncoder();

export function authEnabled(): boolean {
  return Boolean(process.env.AUTH_SECRET);
}

async function sign(payload: string): Promise<string> {
  const key = await crypto.subtle.importKey(
    "raw",
    encoder.encode(process.env.AUTH_SECRET ?? ""),
    { name: "HMAC", hash: "SHA-256" },
    false,
    ["sign"],
  );
  const sig = await crypto.subtle.sign("HMAC", key, encoder.encode(payload));
  return Array.from(new Uint8Array(sig), (b) => b.toString(16).padStart(2, "0")).join("");
}

export async function createSession(userId: number): Promise<string> {
  const expires = Math.floor(Date.now() / 1000) + SESSION_MAX_AGE;
  const payload = `v1.${userId}.${expires}`;
  return `${payload}.${await sign(payload)}`;
}

/** The signed-in user's id, or null for a missing, forged or expired cookie. */
export async function readSession(cookie: string | undefined): Promise<number | null> {
  if (!cookie || !authEnabled()) return null;
  const parts = cookie.split(".");
  if (parts.length !== 4 || parts[0] !== "v1") return null;
  const [, id, expires, sig] = parts;
  if (!safeEqual(sig, await sign(`v1.${id}.${expires}`))) return null;
  if (!/^\d+$/.test(id) || !/^\d+$/.test(expires)) return null;
  if (Number(expires) < Date.now() / 1000) return null;
  return Number(id);
}

export const sessionCookieOptions = {
  httpOnly: true,
  secure: process.env.NODE_ENV === "production",
  sameSite: "lax" as const,
  path: "/",
  maxAge: SESSION_MAX_AGE,
};

/** Length-independent-time string comparison for equal-length tokens. */
export function safeEqual(a: string, b: string): boolean {
  if (a.length !== b.length) return false;
  let diff = 0;
  for (let i = 0; i < a.length; i++) diff |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return diff === 0;
}

/** Only same-site paths may be redirect targets after sign-in. */
export function safeNext(raw: unknown): string {
  const next = typeof raw === "string" ? raw : "";
  return next.startsWith("/") && !next.startsWith("//") && !next.startsWith("/\\") ? next : "/";
}
