"use client";

import { useState, type KeyboardEvent } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";

type Mode = "signin" | "signup";

/** What each error code from /auth/* means, in words for the person signing in. */
const ERRORS: Record<string, string> = {
  invalid: "That email and password don’t match. Try again.",
  exists: "There’s already an account with that email. Sign in instead.",
  weak: "Use at least 8 characters for your password.",
  email: "Enter a valid email address.",
  backend: "Can’t reach the server right now. Try again in a minute.",
};

function withParams(path: string, params: Record<string, string | null>) {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v) q.set(k, v);
  const s = q.toString();
  return s ? `${path}?${s}` : path;
}

/** Plain form POSTs, so sign-in works before JavaScript loads. */
export function SignInForm({
  next,
  error,
  mode,
}: {
  next: string;
  error: string | null;
  mode: Mode;
}) {
  const [busy, setBusy] = useState(false);
  const [show, setShow] = useState(false);
  const [caps, setCaps] = useState(false);
  const message = error && !busy ? (ERRORS[error] ?? ERRORS.backend) : null;
  const pwError = message && (error === "invalid" || error === "weak");
  const emailError = message && (error === "exists" || error === "email");
  const onKey = (e: KeyboardEvent<HTMLInputElement>) => setCaps(e.getModifierState?.("CapsLock") ?? false);
  const signup = mode === "signup";
  const nextParam = next !== "/" ? next : null;

  return (
    <div className="lg-form">
      <form
        method="post"
        action={signup ? "/auth/signup" : "/auth/login"}
        onSubmit={() => setBusy(true)}
        className="lg-form"
      >
        <input type="hidden" name="next" value={next} />

        {signup ? (
          <>
            <label htmlFor="name">
              Name <span className="lg-opt">(optional)</span>
            </label>
            <div className="lg-field lg-gap">
              <input id="name" name="name" autoComplete="name" maxLength={200} />
            </div>
          </>
        ) : null}

        <label htmlFor="email">Email</label>
        <div className={`lg-field lg-gap ${emailError ? "lg-field-err" : ""}`}>
          <input
            id="email"
            type="email"
            name="email"
            required
            autoFocus
            autoComplete={signup ? "email" : "username"}
            spellCheck={false}
            aria-invalid={emailError ? true : undefined}
          />
        </div>

        <label htmlFor="password">Password</label>
        <div className={`lg-field ${pwError ? "lg-field-err" : ""}`}>
          <input
            id="password"
            type={show ? "text" : "password"}
            name="password"
            required
            minLength={signup ? 8 : undefined}
            autoComplete={signup ? "new-password" : "current-password"}
            spellCheck={false}
            onKeyDown={onKey}
            onKeyUp={onKey}
            aria-invalid={pwError ? true : undefined}
            aria-describedby={message ? "signin-error" : caps ? "signin-caps" : signup ? "pw-hint" : undefined}
          />
          <button
            type="button"
            className="lg-reveal"
            onClick={() => setShow((v) => !v)}
            aria-pressed={show}
            aria-controls="password"
          >
            {show ? "Hide" : "Show"}
          </button>
        </div>

        {message ? (
          <p id="signin-error" role="alert" className="lg-msg lg-msg-err">
            {message}
          </p>
        ) : caps ? (
          <p id="signin-caps" className="lg-msg">
            Caps Lock is on.
          </p>
        ) : signup ? (
          <p id="pw-hint" className="lg-msg">
            At least 8 characters.
          </p>
        ) : null}

        <button type="submit" disabled={busy} className="lg-submit">
          {busy ? (
            <>
              <span className="lg-spin" aria-hidden />
              {signup ? "Creating account…" : "Signing in…"}
            </>
          ) : (
            <>
              {signup ? "Create account" : "Sign in"} <span aria-hidden>→</span>
            </>
          )}
        </button>
      </form>

      <p className="lg-switch">
        {signup ? "Already have an account? " : "New here? "}
        <Link href={withParams("/login", { mode: signup ? null : "signup", next: nextParam })} replace>
          {signup ? "Sign in" : "Create an account"}
        </Link>
      </p>
    </div>
  );
}

export function SignInFromUrl() {
  const params = useSearchParams();
  return (
    <SignInForm
      next={params.get("next") ?? "/"}
      error={params.get("error")}
      mode={params.get("mode") === "signup" ? "signup" : "signin"}
    />
  );
}

