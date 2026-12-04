import { NextResponse, type NextRequest } from "next/server";
import { authCall } from "@/lib/backend";
import { backToLogin, isUser, signedIn, slowDown } from "@/lib/authflow";
import { authEnabled, safeNext } from "@/lib/session";

/** Email + password sign-in. A plain form POST, so it works before JavaScript loads. */
export async function POST(req: NextRequest) {
  const form = await req.formData();
  const next = safeNext(form.get("next"));
  if (!authEnabled()) return NextResponse.redirect(new URL(next, req.url), 303);

  const { status, data } = await authCall("login", {
    email: String(form.get("email") ?? ""),
    password: String(form.get("password") ?? ""),
  });
  if (status === 200 && isUser(data)) return signedIn(req, data, next);
  if (status === 0 || status >= 500) return backToLogin(req, "backend", next);

  await slowDown();
  return backToLogin(req, "invalid", next);
}
