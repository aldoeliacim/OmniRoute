// Run as the omniroute user with DATA_DIR set. Re-enables one connection that was wrongly
// auto-banned, through the supported provider API, and reads it back.
const [pkg, id] = process.argv.slice(2);
const { apiFetch } = await import(`${pkg}/bin/cli/api.mjs`);
const res = await apiFetch(`/api/providers/${id}`, {
  method: "PUT",
  body: { isActive: true, testStatus: "active", lastError: null, lastErrorType: null, rateLimitedUntil: null },
});
const back = await apiFetch(`/api/providers/${id}`, { method: "GET" });
const json = typeof back.json === "function" ? await back.json() : back.data ?? back;
const c = json.connection ?? json;
console.log(JSON.stringify({ put_status: res.status ?? res.statusCode, isActive: c?.isActive, testStatus: c?.testStatus, lastError: c?.lastError ?? null }));
