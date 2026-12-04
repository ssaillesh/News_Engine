import { NextResponse, type NextRequest } from "next/server";
import { authCall } from "@/lib/backend";
import { backToLogin, isUser, signedIn } from "@/lib/authflow";
import { authEnabled, safeNext } from "@/lib/session";

const MIN_PASSWORD = 8; // matches the backend's rule (archiver.web.auth)

/** Create an email + password account and sign straight in. */
export async function POST(req: NextRequest) {
  const form = await req.formData();
  const next = safeNext(form.get("next"));
  if (!authEnabled()) return NextResponse.redirect(new URL(next, req.url), 303);

  const password = String(form.get("password") ?? "");
  if (password.length < MIN_PASSWORD) return backToLogin(req, "weak", next, "signup");

  const name = String(form.get("name") ?? "").trim();
  const { status, data } = await authCall("signup", {
    email: String(form.get("email") ?? ""),
    password,
    ...(name ? { name } : {}),
  });
  if (status === 201 && isUser(data)) return signedIn(req, data, next);
  if (status === 409) return backToLogin(req, "exists", next, "signup");
  if (status === 422) return backToLogin(req, "email", next, "signup");
  return backToLogin(req, "backend", next, "signup");
}
