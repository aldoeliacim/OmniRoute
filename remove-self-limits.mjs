// Run as the omniroute user: remove self-imposed limits (Aldo, 2026-11-03 "do all").
const [pkg, ...enableIds] = process.argv.slice(2);
const { apiFetch } = await import(`${pkg}/bin/cli/api.mjs`);
const show = async (label, p) => {
  const r = await p;
  let body = "";
  try { body = JSON.stringify(typeof r.json === "function" ? await r.json() : r.data ?? r).slice(0, 220); } catch {}
  console.log(label, r.status ?? r.statusCode, body.replace(/"(apiKey|accessToken|refreshToken|token)":"[^"]*"/g, '"$1":"<r>"'));
};
// 1. no forced auto-protection of API-key providers
await show("flag RATE_LIMIT_AUTO_ENABLE=false", apiFetch("/api/settings/feature-flags", { method: "PUT", body: { key: "RATE_LIMIT_AUTO_ENABLE", value: "false" } }));
// 1+2+3. request queue auto-enable off; cooldowns follow upstream retry hints; breaker effectively off
const profile = { failureThreshold: 1000, degradationThreshold: 5, resetTimeoutMs: 1000 };
await show("resilience PATCH", apiFetch("/api/resilience", {
  method: "PATCH",
  body: {
    requestQueue: { autoEnableApiKeyProviders: false },
    connectionCooldown: { oauth: { useUpstreamRetryHints: true }, apikey: { useUpstreamRetryHints: true } },
    providerBreaker: { oauth: profile, apikey: profile },
  },
}));
// 5. re-enable the healthy-but-disabled connections
for (const id of enableIds) await show(`enable ${id.slice(0, 8)}`, apiFetch(`/api/providers/${id}`, { method: "PUT", body: { isActive: true } }));
const r = await apiFetch("/api/resilience", { method: "GET" });
const j = typeof r.json === "function" ? await r.json() : r.data ?? r;
const s = j.settings ?? j;
console.log("readback", JSON.stringify({ rq: s.requestQueue?.autoEnableApiKeyProviders, cd: s.connectionCooldown, br: s.providerBreaker }));
const rl = await apiFetch("/api/rate-limits", { method: "GET" });
const rj = typeof rl.json === "function" ? await rl.json() : rl.data ?? rl;
console.log("limiter-enabled connections now:", rj.connections.filter((c) => c.enabled).map((c) => c.provider).join(",") || "none");
