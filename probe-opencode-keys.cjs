// Run as the omniroute user. Prints ONLY statuses, lengths and hash prefixes — never a key.
const fs = require("fs");
const crypto = require("crypto");
const Database = null;
const env = fs.readFileSync("/var/lib/omniroute/.env", "utf8");
const secret = (env.split("\n").find((l) => l.trim().startsWith("STORAGE_ENCRYPTION_KEY=")) || "")
  .split("=").slice(1).join("=").trim().replace(/^["'](.*)["']$/, "$1");
const key = crypto.scryptSync(secret, "omniroute-field-encryption-v1", 32);
function dec(v) {
  const [iv, ct, tag] = v.slice("enc:v1:".length).split(":");
  const d = crypto.createDecipheriv("aes-256-gcm", key, Buffer.from(iv, "hex"), { authTagLength: 16 });
  d.setAuthTag(Buffer.from(tag, "hex"));
  return d.update(ct, "hex", "utf8") + d.final("utf8");
}
const rows = JSON.parse(process.argv[2]);
const h = (s) => crypto.createHash("sha256").update(s).digest("hex").slice(0, 10);
(async () => {
  const keys = {};
  for (const [provider, enc] of rows) {
    keys[provider] = dec(enc);
    console.log(provider, "len", keys[provider].length, "sha", h(keys[provider]), "prefix", keys[provider].slice(0, 3));
  }
  console.log("same_key", keys["opencode-zen"] === keys["opencode-go"]);
  const probes = [
    ["zen models x-api-key", "https://opencode.ai/zen/v1/models", { "x-api-key": keys["opencode-zen"] }],
    ["zen models bearer", "https://opencode.ai/zen/v1/models", { Authorization: `Bearer ${keys["opencode-zen"]}` }],
    ["go key on zen bearer", "https://opencode.ai/zen/v1/models", { Authorization: `Bearer ${keys["opencode-go"]}` }],
    ["zen usage (key-scoped)", "https://opencode.ai/zen/go/v1/usage", { Authorization: `Bearer ${keys["opencode-zen"]}` }],
    ["go usage (key-scoped)", "https://opencode.ai/zen/go/v1/usage", { Authorization: `Bearer ${keys["opencode-go"]}` }],
  ];
  probes.length = 0;
  const bogus = "oc_" + "x".repeat(48);
  for (const [label, k] of [["zen", keys["opencode-zen"]], ["go", keys["opencode-go"]], ["bogus", bogus]]) {
    probes.push([`${label} x-api-key /messages (empty body)`, "https://opencode.ai/zen/v1/messages", { "x-api-key": k, "content-type": "application/json", "anthropic-version": "2023-06-01" }, "{}"]);
  }
  for (const [name, url, headers, reqBody] of probes) {
    try {
      const r = await fetch(url, { method: reqBody ? "POST" : "GET", body: reqBody, headers: { ...headers, "user-agent": "opencode/1.18.31" } });
      const body = (await r.text()).replace(/sk-[A-Za-z0-9_-]+/g, "<k>").slice(0, 120).replace(/\s+/g, " ");
      console.log(name, r.status, body);
    } catch (e) { console.log(name, "ERR", e.cause?.code || e.message); }
  }
})();
