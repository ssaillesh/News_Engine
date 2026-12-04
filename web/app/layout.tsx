import type { Metadata } from "next";
import { Archivo, IBM_Plex_Mono } from "next/font/google";
import { Shell } from "@/components/Shell";
import { authEnabled } from "@/lib/session";
import "./globals.css";

const archivo = Archivo({ variable: "--font-archivo", subsets: ["latin"], weight: ["400", "500", "600", "700"] });
const plexMono = IBM_Plex_Mono({ variable: "--font-plex-mono", subsets: ["latin"], weight: ["400", "500", "600"] });

const DESCRIPTION =
  "A markets terminal linking Washington, the news and prices: every story scored for sentiment and market impact, next to the stocks, sectors and prediction markets it moves.";

// The link preview (app/opengraph-image.png) is what people see when the URL is
// shared, so every page carries the same name, description and card.
export const metadata: Metadata = {
  title: { default: "The Hub", template: "%s · The Hub" },
  description: DESCRIPTION,
  applicationName: "The Hub",
  openGraph: { type: "website", siteName: "The Hub", title: "The Hub · From policy to price", description: DESCRIPTION },
  twitter: { card: "summary_large_image", title: "The Hub · From policy to price", description: DESCRIPTION },
};

// Applied before first paint so a light-theme choice never flashes dark.
const THEME_SCRIPT = `try{var t=localStorage.getItem("hub:theme");if(t==="light"||t==="dark")document.documentElement.dataset.theme=t}catch(e){}`;

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html lang="en" data-theme="dark" className={`${archivo.variable} ${plexMono.variable}`} suppressHydrationWarning>
      <head>
        <script dangerouslySetInnerHTML={{ __html: THEME_SCRIPT }} />
      </head>
      <body>
        {/* Server config, known at build time: show "Logout" only when the gate is on. */}
        <Shell signOut={authEnabled()}>{children}</Shell>
      </body>
    </html>
  );
}
