import { NextResponse, type NextRequest } from "next/server";
import { SESSION_COOKIE, authEnabled, readSession } from "@/lib/session";

/** Gate the whole site behind a signed-in account when AUTH_SECRET is set. */
export async function proxy(req: NextRequest) {
  if (!authEnabled()) return NextResponse.next();

  const { pathname, search } = req.nextUrl;
  if (pathname === "/login" || pathname.startsWith("/auth/")) return NextResponse.next();

  if ((await readSession(req.cookies.get(SESSION_COOKIE)?.value)) !== null) return NextResponse.next();

  if (pathname.startsWith("/api/")) {
    return NextResponse.json({ detail: "Sign in required." }, { status: 401 });
  }
  const login = new URL("/login", req.url);
  if (pathname !== "/") login.searchParams.set("next", pathname + search);
  return NextResponse.redirect(login);
}

// The logo, app icon and link-preview card are public: the sign-in page and link
// previews (fetched by crawlers with no session) need them.
export const config = {
  matcher: ["/((?!_next/static|_next/image|favicon.ico|icon.png|sm-mark.png|opengraph-image).*)"],
};
