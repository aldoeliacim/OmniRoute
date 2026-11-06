import { createHmac, randomBytes } from "crypto";
import { isOwnListenerSelfHop, SELF_HOP_HEADER } from "@omniroute/open-sse/utils/selfHop.ts";
import { timingSafeCompare } from "@/shared/utils/timingSafeCompare";
import { getProcessStore, sharedSymbol } from "@/shared/utils/processSingleton";

const ADMISSION_BYPASS_VALUE = "internal";
const FINGERPRINT_KEY = "omniroute-admission-fingerprint-v1";

export const ADMISSION_BYPASS_HEADER = "x-omniroute-admission-bypass";

export function resolveSessionId(request: Request): string {
  const authHeader = request.headers.get("authorization") || "";
  const bearerMatch = /^bearer\s+(\S+)$/i.exec(authHeader.trim());
  if (bearerMatch) return fingerprint(bearerMatch[1]);

  const xApiKey = request.headers.get("x-api-key")?.trim();
  if (xApiKey) return fingerprint(xApiKey);

  const xGoogApiKey = request.headers.get("x-goog-api-key")?.trim();
  return xGoogApiKey ? fingerprint(xGoogApiKey) : "anonymous";
}

// Lazily generated, held in memory only for the lifetime of this process — never
// persisted, never logged. Used ONLY as the last-resort self-loop bearer when the
// operator hasn't set OMNIROUTE_API_KEY/ROUTER_API_KEY (#13679: the previous fallback
// was the checked-in literal "sk_omniroute", a predictable shared secret anyone reading
// the source could forge). Both the in-process caller (audioBridgeHelpers /
// visionBridgeHelpers) and the verifiers (isInternalAdmissionBypass, API-key
// validation) read this same value. It lives on globalThis because the proxy (Next
// middleware bundle) and the route handlers load separate copies of this module.
const SELF_LOOP_SECRET_KEY = sharedSymbol("selfLoopSecret");
const selfLoopStore = globalThis as unknown as Record<symbol, string | undefined>;

function getGeneratedSelfLoopSecret(): string {
  return getProcessStore("selfLoopSecret", () => randomBytes(32).toString("hex"));
}

/** The generated self-loop secret, or null when none was created yet. Never creates it. */
export function peekGeneratedSelfLoopSecret(): string | null {
  return selfLoopStore[SELF_LOOP_SECRET_KEY] ?? null;
}

export function resolveSelfLoopBearer(): string {
  return (
    process.env.OMNIROUTE_API_KEY?.trim() ||
    process.env.ROUTER_API_KEY?.trim() ||
    getGeneratedSelfLoopSecret()
  );
}

export function isInternalAdmissionBypass(request: Request): boolean {
  // #13593: our own fetch to this listener already holds the parent lease.
  if (isOwnListenerSelfHop(request.headers.get(SELF_HOP_HEADER))) return true;

  const bypass =
    request.headers.get(ADMISSION_BYPASS_HEADER)?.trim().toLowerCase() === ADMISSION_BYPASS_VALUE;
  if (!bypass) return false;
  return isSelfLoopAuthorization(request.headers.get("authorization"));
}

/** Whether `authorization` presents this process's self-loop bearer. */
function isSelfLoopAuthorization(authorization: string | null | undefined): boolean {
  const match = /^bearer\s+(\S+)$/i.exec((authorization || "").trim());
  if (!match) return false;
  // This gates bypasses on a shared secret, so the compare is
  // constant-time — `===` leaks matching-prefix length (GHSA-7434 class).
  return timingSafeCompare(match[1].trim().toLowerCase(), resolveSelfLoopBearer().toLowerCase());
}

export const INTERNAL_TEST_HEADER = "x-internal-test";

/**
 * The `x-internal-test` mark of a request (a live model test, or another internal probe),
 * honoured only when the request is OmniRoute's own: a fetch to this listener carrying the
 * per-process self-hop token, or an in-process call presenting the self-loop bearer. A live
 * test bypasses connection cooldowns, circuit breakers and quota policy, so a mark that a
 * client sets itself is ignored.
 */
export function trustedInternalTestMark(
  getHeader: (name: string) => string | null | undefined
): string | null {
  const mark = getHeader(INTERNAL_TEST_HEADER)?.trim();
  if (!mark) return null;
  const own =
    isOwnListenerSelfHop(getHeader(SELF_HOP_HEADER)) ||
    isSelfLoopAuthorization(getHeader("authorization"));
  return own ? mark : null;
}

/** Drop a client-set `x-internal-test` mark from a header record handed downstream. */
export function dropUntrustedInternalTestMark(headers: Record<string, string>): void {
  if (trustedInternalTestMark((name) => headers[name])) return;
  for (const key of Object.keys(headers)) {
    if (key.toLowerCase() === INTERNAL_TEST_HEADER) delete headers[key];
  }
}

function fingerprint(value: string): string {
  // Deterministic admission-lane fingerprint, never password verification.
  return `key_${createHmac("sha256", FINGERPRINT_KEY).update(value).digest("hex").slice(0, 16)}`;
}
