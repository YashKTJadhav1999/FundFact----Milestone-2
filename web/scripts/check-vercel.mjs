// Fails a Vercel build while web/vercel.json still points /api at the placeholder Railway domain
// (a site whose API calls all fail is worse than a failed deploy). Runs only on Vercel (VERCEL=1).
import { readFileSync } from "node:fs";

if (process.env.VERCEL) {
  const cfg = JSON.parse(readFileSync(new URL("../vercel.json", import.meta.url), "utf8"));
  const api = (cfg.rewrites ?? []).find((r) => r.source.startsWith("/api"));
  if (!api || api.destination.includes("RAILWAY-DOMAIN")) {
    console.error("web/vercel.json: set the /api rewrite destination to your Railway domain before deploying.");
    process.exit(1);
  }
  console.log(`API rewrite -> ${api.destination}`);
}
