// Run as omniroute. Sets isActive on one provider connection by provider id; prints id + state only.
const [pkg, provider, active] = process.argv.slice(2);
const { apiFetch } = await import(`${pkg}/bin/cli/api.mjs`);
const parse = async (r) => (typeof r.json === "function" ? await r.json() : r.data ?? r);
const list = await parse(await apiFetch("/api/providers", { method: "GET" }));
const conns = (list.connections || list || []).filter((c) => c.provider === provider);
for (const c of conns) {
  const r = await apiFetch(`/api/providers/${c.id}`, { method: "PUT", body: { isActive: active === "true" } });
  const j = await parse(r);
  console.log(provider, c.id.slice(0, 8), r.status ?? r.statusCode, "isActive=", (j.connection ?? j).isActive);
}
if (!conns.length) console.log(provider, "no connection");
