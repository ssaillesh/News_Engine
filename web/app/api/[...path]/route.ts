import type { NextRequest } from "next/server";
import { BACKEND, BACKEND_LABEL, BACKEND_OK, backendHeaders } from "@/lib/backend";
import { SESSION_COOKIE, authEnabled, readSession } from "@/lib/session";

/**
 * Same-origin proxy to the FastAPI backend.
 *
 * The browser only ever talks to this app, so there is no CORS to configure,
 * and the hub token (HUB_WRITE_TOKEN) is attached here on the server instead
 * of being shipped to the client bundle. proxy.ts has already checked the
 * visitor's sign-in by the time a request reaches this handler; the signed-in
 * account's id goes to the backend as X-User-Id, which the backend trusts only
 * alongside the hub token, so each person reads and edits only their own
 * watchlist and holdings.
 */
async function forward(req: NextRequest, ctx: RouteContext<"/api/[...path]">) {
  if (!BACKEND_OK) {
    return Response.json(
      { detail: "BACKEND_URL must be the API server's http(s) address, not a database URL." },
      { status: 500 },
    );
  }
  const { path } = await ctx.params;
  // Sign-up and sign-in go through /auth/* on this site, never straight through:
  // with the hub token attached, the backend would take any identity it was handed.
  if (path[0] === "auth") return Response.json({ detail: "Not found" }, { status: 404 });

  const userId = await readSession(req.cookies.get(SESSION_COOKIE)?.value);
  if (authEnabled() && userId === null) {
    return Response.json({ detail: "Sign in required." }, { status: 401 });
  }

  const target = `${BACKEND}/api/${path.map(encodeURIComponent).join("/")}${req.nextUrl.search}`;
  const headers = backendHeaders(userId);
  const contentType = req.headers.get("content-type");
  if (contentType) headers.set("content-type", contentType);

  const hasBody = req.method !== "GET" && req.method !== "HEAD";
  try {
    const upstream = await fetch(target, {
      method: req.method,
      headers,
      body: hasBody ? await req.text() : undefined,
      cache: "no-store",
    });
    if (upstream.status === 401 && userId !== null) {
      // The session is validly signed but its account is gone (deleted by an
      // admin): drop the cookie and answer as for any expired session, which
      // sends the browser back to the sign-in page (lib/api.ts).
      const detail = ((await upstream.json().catch(() => null)) as { detail?: unknown } | null)?.detail;
      if (detail === "account not found") {
        const res = Response.json({ detail: "Sign in required." }, { status: 401 });
        res.headers.append("set-cookie", `${SESSION_COOKIE}=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax`);
        return res;
      }
      return Response.json({ detail }, { status: 401 });
    }
    return new Response(upstream.body, {
      status: upstream.status,
      headers: { "content-type": upstream.headers.get("content-type") ?? "application/json" },
    });
  } catch {
    return Response.json(
      { detail: `Backend unreachable at ${BACKEND_LABEL}. Is the API server running?` },
      { status: 502 },
    );
  }
}

export const GET = forward;
export const POST = forward;
export const PATCH = forward;
export const DELETE = forward;
