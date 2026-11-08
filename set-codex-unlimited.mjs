const [pkg, ...ids] = process.argv.slice(2);
const { apiFetch } = await import(`${pkg}/bin/cli/api.mjs`);
for (const id of ids) {
  const res = await apiFetch(`/api/providers/${id}`, { method: "PUT", body: { maxConcurrent: null, rateLimitOverrides: {} } });
  console.log(id.slice(0, 8), "put", res.status ?? res.statusCode);
}
