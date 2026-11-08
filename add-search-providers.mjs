// Run as omniroute. Reads {brave, tavily, parallel, firecrawl} keys as JSON on stdin (never
// printed), creates the search/fetch provider connections, prints only ids and statuses.
const [pkg] = process.argv.slice(2);
const { apiFetch } = await import(`${pkg}/bin/cli/api.mjs`);
const chunks = [];
for await (const c of process.stdin) chunks.push(c);
const keys = JSON.parse(Buffer.concat(chunks).toString("utf8"));
const parse = async (r) => (typeof r.json === "function" ? await r.json() : r.data ?? r);
const wanted = [
  { provider: "searxng-search", name: "local SearXNG (127.0.0.1:8888)", apiKey: "", providerSpecificData: { baseUrl: "http://127.0.0.1:8888" } },
  { provider: "firecrawl", name: "local Firecrawl (127.0.0.1:3002)", apiKey: keys.firecrawl || "self-hosted", providerSpecificData: {} },
  { provider: "brave-search", name: "Brave (free tier)", apiKey: keys.brave },
  { provider: "tavily-search", name: "Tavily", apiKey: keys.tavily },
  { provider: "parallel-search", name: "Parallel", apiKey: keys.parallel },
];
const existing = await parse(await apiFetch("/api/providers", { method: "GET" }));
const have = new Set((existing.connections || existing || []).map((c) => c.provider));
for (const w of wanted) {
  if (have.has(w.provider)) { console.log(w.provider, "exists — skipped"); continue; }
  if (w.apiKey === undefined) { console.log(w.provider, "no key — skipped"); continue; }
  const r = await apiFetch("/api/providers", { method: "POST", body: { ...w, testStatus: "active" } });
  const j = await parse(r);
  const c = j.connection ?? j;
  console.log(w.provider, r.status ?? r.statusCode, c?.id ? c.id.slice(0, 8) : JSON.stringify(j).slice(0, 160));
}
