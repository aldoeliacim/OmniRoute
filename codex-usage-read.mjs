// Run as omniroute: read live usage for the two Codex connections through OmniRoute's own API.
const [pkg] = process.argv.slice(2);
const { apiFetch } = await import(`${pkg}/bin/cli/api.mjs`);
for (const id of ["11ffd3f1-2cf5-416f-ac39-390db3bd4902", "f58a26a9-3bb6-4c97-aad4-a7205de096bf"]) {
  const r = await apiFetch(`/api/usage/${id}`, { method: "GET" });
  const j = typeof r.json === "function" ? await r.json() : r.data ?? r;
  const pick = (o) => JSON.stringify(o, (k, v) => (/token|email|account_id|user_id/i.test(k) ? undefined : v)).slice(0, 900);
  console.log(id.slice(0, 8), r.status ?? "", pick(j));
}
