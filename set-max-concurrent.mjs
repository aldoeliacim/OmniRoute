// Run as the omniroute user with DATA_DIR set. Sets maxConcurrent on the given Codex connections
// (column + rate-limit override) through the supported provider API and reads it back.
const [pkg, cap, ...ids] = process.argv.slice(2);
const { apiFetch } = await import(`${pkg}/bin/cli/api.mjs`);
const n = Number(cap);
for (const id of ids) {
  const res = await apiFetch(`/api/providers/${id}`, {
    method: "PUT",
    body: { maxConcurrent: n, rateLimitOverrides: { maxConcurrent: n } },
  });
  const back = await apiFetch(`/api/providers/${id}`, { method: "GET" });
  const json = typeof back.json === "function" ? await back.json() : back.data ?? back;
  const c = json.connection ?? json;
  console.log(JSON.stringify({ id: id.slice(0, 8), put: res.status ?? res.statusCode, maxConcurrent: c?.maxConcurrent, overrides: c?.rateLimitOverrides ?? null, protection: c?.rateLimitProtection }));
}
const rl = await apiFetch(`/api/rate-limits`, { method: "GET" });
const rj = typeof rl.json === "function" ? await rl.json() : rl.data ?? rl;
console.log("rate-limits:", JSON.stringify(rj).replace(/"(access|refresh|id_)?[Tt]oken[^"]*":"[^"]*"/g, '"<redacted>"').slice(0, 600));
