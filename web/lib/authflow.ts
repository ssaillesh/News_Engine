import { NextResponse, type NextRequest } from "next/server";
import type { BackendUser } from "./backend";
import { SESSION_COOKIE, createSession, sessionCookieOptions } from "./session";

/** Error codes the sign-in page knows how to explain (see app/login/SignIn.tsx). */
export type AuthError = "invalid" | "exists" | "weak" | "email" | "backend";

/** Sign the user in on this device and continue to `next`. */
export async function signedIn(req: NextRequest, user: BackendUser, next: string) {
  const res = NextResponse.redirect(new URL(next, req.url), 303);
  res.cookies.set(SESSION_COOKIE, await createSession(user.id), sessionCookieOptions);
  return res;
}

export function backToLogin(
  req: NextRequest,
  error: AuthError,
  next: string,
  mode: "signin" | "signup" = "signin",
) {
  const url = new URL("/login", req.url);
  url.searchParams.set("error", error);
  if (mode === "signup") url.searchParams.set("mode", "signup");
  if (next !== "/") url.searchParams.set("next", next);
  return NextResponse.redirect(url, 303);
}

/** A pause per failed attempt makes online password guessing slow without a rate-limit store. */
export const slowDown = () => new Promise((r) => setTimeout(r, 1000));

export function isUser(data: unknown): data is BackendUser {
  return typeof data === "object" && data !== null && typeof (data as BackendUser).id === "number";
}
