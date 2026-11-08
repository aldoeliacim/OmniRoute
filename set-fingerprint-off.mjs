// Run as the omniroute user with DATA_DIR set. Sets codexFingerprintMode=off on the given
// Codex connections through the supported provider API and reads each back.
const pkg = process.argv[2];
const ids = process.argv.slice(3);
const { apiFetch } = await import(`${pkg}/bin/cli/api.mjs`);
for (const id of ids) {
  const res = await apiFetch(`/api/providers/${id}`, {
    method: "PUT",
    body: { providerSpecificData: { codexFingerprintMode: "off" } },
  });
  const status = res.status ?? res.statusCode;
  const back = await apiFetch(`/api/providers/${id}`, { method: "GET" });
  const json = typeof back.json === "function" ? await back.json() : back.data ?? back;
  const conn = json.connection ?? json;
  console.log(JSON.stringify({ id, put_status: status, mode_after: conn?.providerSpecificData?.codexFingerprintMode ?? null }));
}
