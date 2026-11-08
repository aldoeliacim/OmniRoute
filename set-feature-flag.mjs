// Run as omniroute: set a feature flag through its session/manage-key-gated route using a
// short-lived manage-scoped API key that is deleted on every path. Never prints the key.
const [pkg, flag, value] = process.argv.slice(2);
const { apiFetch } = await import(`${pkg}/bin/cli/api.mjs`);
const parse = async (r) => (typeof r.json === "function" ? await r.json() : r.data ?? r);
const created = await parse(await apiFetch("/api/keys", { method: "POST", body: { name: "tmp-flag-edit", scopes: ["manage"] } }));
const rec = created.key && typeof created.key === "object" ? created.key : created;
const secret = typeof rec.key === "string" ? rec.key : created.apiKey;
const id = rec.id ?? created.id;
try {
  if (!secret || !id) throw new Error("key creation returned no key/id");
  const res = await fetch("http://127.0.0.1:20128/api/settings/feature-flags", {
    method: "PUT",
    headers: { authorization: `Bearer ${secret}`, "content-type": "application/json" },
    body: JSON.stringify({ key: flag, value }),
  });
  console.log("PUT", flag, value, res.status, (await res.text()).slice(0, 200));
  const back = await fetch("http://127.0.0.1:20128/api/settings/feature-flags", { headers: { authorization: `Bearer ${secret}` } });
  const j = await back.json();
  const f = (j.flags || j).find?.((x) => x.key === flag);
  console.log("readback", JSON.stringify(f ? { key: f.key, effectiveValue: f.effectiveValue, source: f.source } : j).slice(0, 200));
} finally {
  if (id) {
    const d = await apiFetch(`/api/keys/${id}`, { method: "DELETE" });
    console.log("temp key deleted", d.status ?? d.statusCode);
  }
}
