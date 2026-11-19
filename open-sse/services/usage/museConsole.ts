import { z } from "zod";

import { throttleQuotaFetch } from "../quotaFetchThrottle.ts";
import { sanitizeErrorMessage } from "../../utils/error.ts";
import { createQuotaFromUsage, type UsageQuota } from "./quota.ts";
import { toRecord } from "./scalars.ts";

type JsonRecord = Record<string, unknown>;

const CONSOLE_BASE_URL = "https://dev.meta.ai/api/portal";
const CONSOLE_FETCH_TIMEOUT_MS = 8_000;
const SESSION_COOKIE_NAME = "llama_dev_sess";

const ACQUISITION_PATH = "DevTools > Application > Cookies > dev.meta.ai > llama_dev_sess";

const MISSING_COOKIE_HINT =
  `Muse Code live quota needs the dev.meta.ai console cookie (${SESSION_COOKIE_NAME}). ` +
  `Get it at ${ACQUISITION_PATH} (logged in at dev.meta.ai), then paste it into the ` +
  "connection's museConsoleSession field or set MUSE_CONSOLE_SESSION.";

const EXPIRED_COOKIE_HINT =
  `Muse Code console cookie expired or was rejected — re-paste the ${SESSION_COOKIE_NAME} ` +
  `cookie from ${ACQUISITION_PATH} into the connection's museConsoleSession field or ` +
  "MUSE_CONSOLE_SESSION.";

/**
 * Pull the `llama_dev_sess` value out of a bare value or a full Cookie header.
 * A header (explicit `Cookie:` prefix, or several `;`-separated pairs) that
 * carries no `llama_dev_sess` yields "" so an unrelated cookie is never sent
 * to dev.meta.ai as the session.
 */
function extractSessionValue(raw: string): string {
  if (/[\r\n]/.test(raw)) return "";
  const trimmed = raw.trim();
  // Strip one optional `Cookie:` prefix first so the single-pair form
  // `Cookie: llama_dev_sess=…` matches the key=value branch below.
  const stripped = trimmed.replace(/^Cookie:\s*/i, "");
  const hadHeaderPrefix = stripped.length !== trimmed.length;
  // Accept a full `Cookie: a=1; llama_dev_sess=…; b=2` header (or a bare
  // `llama_dev_sess=…` pair) and keep only the session pair.
  const labelled = stripped.match(/(?:^|;\s*)llama_dev_sess=([^;\s]+)/);
  if (!labelled && (hadHeaderPrefix || stripped.includes(";"))) return "";
  const value = labelled ? labelled[1] : stripped;
  // Never reuse a value carrying header-injection characters.
  return value.replace(/[\r\n;]/g, "").trim();
}

function getConsoleSession(providerSpecificData?: JsonRecord): string {
  const configured = providerSpecificData?.museConsoleSession;
  if (typeof configured === "string" && configured.trim()) {
    return extractSessionValue(configured);
  }
  const envValue = process.env.MUSE_CONSOLE_SESSION;
  return typeof envValue === "string" && envValue.trim() ? extractSessionValue(envValue) : "";
}

interface PortalFetch {
  status: number;
  body: JsonRecord;
}

async function fetchPortalJson(path: string, session: string): Promise<PortalFetch> {
  await throttleQuotaFetch();
  const signal = AbortSignal.timeout(CONSOLE_FETCH_TIMEOUT_MS);
  const deadline = Date.now() + CONSOLE_FETCH_TIMEOUT_MS;
  const response = await fetch(`${CONSOLE_BASE_URL}${path}`, {
    method: "GET",
    redirect: "error",
    headers: {
      Accept: "application/json",
      Cookie: `${SESSION_COOKIE_NAME}=${session}`,
    },
    signal,
  });
  const body = await readPortalBody(response, signal, deadline);
  return { status: response.status, body };
}

/** Admit only bounded successful JSON; refusals never consume an error payload. */
async function readPortalBody(
  response: Response,
  signal: AbortSignal,
  deadline: number
): Promise<JsonRecord> {
  const reader = response.body?.getReader();
  if (!reader) return {};
  const limit = 256 * 1024;
  let complete = false;
  const cancel = () => {
    void reader.cancel().catch(() => {});
  };
  signal.addEventListener("abort", cancel, { once: true });
  try {
    if (response.status < 200 || response.status >= 300) return {};
    if (Number(response.headers.get("content-length")) > limit) return {};
    const bytes = await readPortalBytes(reader, signal, deadline, limit);
    if (!bytes) return {};
    complete = true;
    return toRecord(JSON.parse(new TextDecoder().decode(bytes)));
  } catch {
    // Invalid or unreadable JSON is unavailable evidence, never a zero allowance.
    return {};
  } finally {
    signal.removeEventListener("abort", cancel);
    if (!complete) cancel();
    reader.releaseLock();
  }
}

/** Keep the byte budget and absolute read deadline independent of JSON/schema parsing. */
async function readPortalBytes(
  reader: ReadableStreamDefaultReader<Uint8Array>,
  signal: AbortSignal,
  deadline: number,
  limit: number
): Promise<Uint8Array | null> {
  const chunks: Uint8Array[] = [];
  let size = 0;
  while (true) {
    if (signal.aborted || Date.now() >= deadline) return null;
    const { done, value } = await reader.read();
    if (signal.aborted || Date.now() >= deadline) return null;
    if (done) break;
    size += value.byteLength;
    if (size > limit) return null;
    chunks.push(value);
  }
  const bytes = new Uint8Array(size);
  let offset = 0;
  for (const chunk of chunks) {
    bytes.set(chunk, offset);
    offset += chunk.byteLength;
  }
  return bytes;
}

function isAuthRejected(status: number): boolean {
  return status === 401 || status === 403;
}

/** The degraded-result message for a portal response that is not a usable 2xx, else null. */
function portalFailureMessage(status: number): string | null {
  if (isAuthRejected(status)) return EXPIRED_COOKIE_HINT;
  if (status < 200 || status >= 300) {
    return `Muse Code console answered HTTP ${status} — live quota is unavailable right now.`;
  }
  return null;
}

type Team = { teamId: string; teamName: string };

// Strict zod shape for GET /teams: an array of { team_id, team_name? }.
// Any missing or empty team_id fails the whole payload → caller degrades.
const teamSchema = z
  .object({
    team_id: z.string().trim().min(1),
    team_name: z.string().trim().optional(),
  })
  .passthrough();

const teamsSchema = z.object({ teams: z.array(teamSchema) }).passthrough();

function parseTeams(body: JsonRecord): Team[] | null {
  const parsed = teamsSchema.safeParse(body);
  if (!parsed.success) return null;
  return parsed.data.teams.map((team) => ({
    teamId: team.team_id,
    teamName: team.team_name || team.team_id,
  }));
}

interface SubscriptionQuota {
  tier: string;
  windowUsed: number;
  windowTotal: number;
  windowResetsAt: number | null;
  weeklyUsed: number;
  weeklyTotal: number;
  weeklyResetsAt: number | null;
}

// Strict zod shape for the subscription-quota object. The four
// window/weekly used+limit values must be finite numbers (non-empty numeric
// strings coerce; null, "" and [] must not become 0), used >= 0 and limits > 0;
// resets, when present, must be positive finite.
const looseNumber = z.union([z.number(), z.string().trim().min(1)]).transform(Number);
const usedNumber = looseNumber.pipe(z.number().finite().nonnegative());
const positiveNumber = looseNumber.pipe(z.number().finite().positive());
const resetsAt = positiveNumber.nullable().optional();

const subscriptionQuotaSchema = z.object({
  tier: z.string().trim().optional(),
  window_weighted_used: usedNumber,
  window_weighted_limit: positiveNumber,
  window_resets_at: resetsAt,
  weekly_weighted_used: usedNumber,
  weekly_weighted_limit: positiveNumber,
  weekly_resets_at: resetsAt,
});

const subscriptionQuotaBodySchema = z
  .object({ subscription_quota: subscriptionQuotaSchema })
  .passthrough();

function parseSubscriptionQuota(body: JsonRecord): SubscriptionQuota | null {
  const parsed = subscriptionQuotaBodySchema.safeParse(body);
  if (!parsed.success) return null;
  const quota = parsed.data.subscription_quota;
  return {
    tier: quota.tier || "Muse Code",
    windowUsed: quota.window_weighted_used,
    windowTotal: quota.window_weighted_limit,
    windowResetsAt: quota.window_resets_at ?? null,
    weeklyUsed: quota.weekly_weighted_used,
    weeklyTotal: quota.weekly_weighted_limit,
    weeklyResetsAt: quota.weekly_resets_at ?? null,
  };
}

function windowQuota(
  used: number,
  total: number,
  resetsAt: number | null,
  label: string
): UsageQuota {
  const exhausted = total > 0 && used > total;
  const quota = createQuotaFromUsage(used, total, resetsAt);
  quota.displayName = exhausted ? `${label} (exhausted)` : label;
  return quota;
}

type LiveResult = { plan: string; quotas: Record<string, UsageQuota> } | { message: string };

async function fetchLiveQuota(
  session: string,
  requestedTeamId: string | null
): Promise<LiveResult> {
  const teamsFetch = await fetchPortalJson("/teams", session);
  const teamsFailure = portalFailureMessage(teamsFetch.status);
  if (teamsFailure) return { message: teamsFailure };

  const teams = parseTeams(teamsFetch.body);
  if (!teams || teams.length === 0) {
    return {
      message: sanitizeErrorMessage(
        "Muse Code console: teams payload unrecognized — cannot map the quota window."
      ),
    };
  }

  let team: Team | undefined;
  if (requestedTeamId) {
    team = teams.find((candidate) => candidate.teamId === requestedTeamId);
    if (!team) {
      // Neither the configured id nor upstream team names are echoed: both are
      // untrusted text that could reach HTML surfaces through the quota message.
      return {
        message:
          "Muse Code console: museTeamId matches none of this account's teams — set it to a " +
          "team_id shown in the console.",
      };
    }
  } else if (teams.length === 1) {
    team = teams[0];
  } else {
    return {
      message:
        "Muse Code console: multiple teams found — set the connection's museTeamId " +
        "(providerSpecificData) to the team_id shown in the console.",
    };
  }

  const quotaFetch = await fetchPortalJson(
    `/teams/${encodeURIComponent(team.teamId)}/subscription-quota`,
    session
  );
  const quotaFailure = portalFailureMessage(quotaFetch.status);
  if (quotaFailure) return { message: quotaFailure };

  const quota = parseSubscriptionQuota(quotaFetch.body);
  if (!quota) {
    return {
      message: sanitizeErrorMessage(
        "Muse Code console: subscription-quota payload unrecognized — cannot map the quota window."
      ),
    };
  }

  return {
    plan: quota.tier,
    quotas: {
      session: windowQuota(
        quota.windowUsed,
        quota.windowTotal,
        quota.windowResetsAt,
        "session window"
      ),
      weekly: windowQuota(
        quota.weeklyUsed,
        quota.weeklyTotal,
        quota.weeklyResetsAt,
        "weekly window"
      ),
    },
  };
}

/** Optional console quota; failures carry only fixed, credential-free diagnostics. */
export async function getMuseConsoleUsage(psd: JsonRecord): Promise<LiveResult> {
  const session = getConsoleSession(psd);
  if (!session) return { message: MISSING_COOKIE_HINT };
  const requestedTeamId =
    typeof psd.museTeamId === "string" && psd.museTeamId.trim() ? psd.museTeamId.trim() : null;
  try {
    return await fetchLiveQuota(session, requestedTeamId);
  } catch {
    return { message: "Muse Code console quota fetch failed (network or timeout)." };
  }
}
