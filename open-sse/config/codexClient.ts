import { z } from "zod";
import type { SafeOutboundFetchOptions } from "@/shared/network/safeOutboundFetch";
import { canStartBackgroundRefresh } from "@/shared/utils/backgroundRefresh";
import {
  CODEX_CLI_RS_ORIGINATOR,
  DEFAULT_CODEX_CLIENT_VERSION,
  getCodexCliRsHeaders as buildCodexCliRsHeaders,
} from "@/shared/constants/codexClient";
import { getCliVersionOverride, type CliVersionSource } from "./cliVersions.ts";

export {
  DEFAULT_CODEX_CLIENT_VERSION,
  CODEX_CLI_RS_ORIGINATOR,
} from "@/shared/constants/codexClient";
const CODEX_VERSION_METADATA_URL = "https://registry.npmjs.org/@openai%2Fcodex/latest";
const CODEX_VERSION_RETRY_MS = 5 * 60 * 1000;
const CODEX_VERSION_METADATA_MAX_BYTES = 64 * 1024;
const CODEX_STABLE_VERSION_PATTERN = /^(0|[1-9]\d{0,8})\.(0|[1-9]\d{0,8})\.(0|[1-9]\d{0,8})$/;
const codexVersionMetadataSchema = z.object({
  name: z.literal("@openai/codex"),
  version: z.string().regex(CODEX_STABLE_VERSION_PATTERN),
});

export type CodexClientVersionFetch = (
  input: string,
  init: SafeOutboundFetchOptions & { method: "GET"; headers: Record<string, string> }
) => Promise<Response>;

type CodexClientVersionSource = "override" | "registry" | "pinned" | "fallback";

let cachedCodexVersion: string | null = null;
let registryObservedAt = 0;
let registryGeneration = 0;
let registryPublication = 0;
let githubGeneration = 0;
let codexVersionRefreshAt = 0;
let codexVersionRefresh: Promise<string> | null = null;
let codexVersionSource: CodexClientVersionSource = "fallback";
const DEFAULT_CODEX_USER_AGENT_PLATFORM = "Windows 10.0.26200";
const DEFAULT_CODEX_USER_AGENT_ARCH = "x64";
const CODEX_VERSION_OVERRIDE_ENV = "CODEX_CLIENT_VERSION";
const CODEX_USER_AGENT_OVERRIDE_ENV = "CODEX_USER_AGENT";
const CODEX_RELEASE_URL = "https://api.github.com/repos/openai/codex/releases/latest";
export const CODEX_VERSION_CACHE_TTL_MS = 6 * 60 * 60 * 1000;
export const CODEX_VERSION_FETCH_TIMEOUT_MS = 20_000;
const SAFE_HEADER_TOKEN_PATTERN = /^[A-Za-z0-9][A-Za-z0-9._-]{0,31}$/;
const SAFE_HEADER_VALUE_PATTERN = /^[\x20-\x7E]{1,200}$/;
const SAFE_CODEX_SESSION_ID_PATTERN = /^[A-Za-z0-9._:-]{1,200}$/;
const CODEX_DOTTED_TRIPLE_PATTERN = CODEX_STABLE_VERSION_PATTERN;

type CodexVersionCache = {
  fetchedAt: number;
  version: string;
};

type FetchLike = typeof fetch;

let versionCache: CodexVersionCache | null = null;
let versionInFlight: Promise<string> | null = null;
// A failed lookup caches nothing, so without this every hot-path call would retry it —
// against an anonymous GitHub API budget of 60 requests/hour per IP.
let versionLookupFailedAt = 0;
export const CODEX_VERSION_RETRY_AFTER_FAILURE_MS = 15 * 60 * 1000;

function describeError(error: unknown): string {
  if (error instanceof Error) return error.message;
  return String(error);
}

/**
 * A silent fallback to the pinned version is indistinguishable from a healthy
 * install: the live catalog just comes back short and #16714 has no trace to
 * follow. Warn once per failed refresh so the operator can see why discovery
 * stopped seeing new models.
 */
function reportCodexVersionFallback(reason: string): void {
  codexVersionSource = "fallback";
  console.warn(
    `[codex] client version refresh failed (${reason}); discovery stays on ` +
      `${selectedObservedVersion()} and may omit models the backend gates behind a newer client`
  );
}

/**
 * Reports the most recent registry refresh outcome. The selected observation and
 * its freshness, including a GitHub fallback and cross-source disagreement, are
 * available from getCodexVersionObservation(). Overrides bypass discovery.
 */
export function getCodexClientVersionSource(): CodexClientVersionSource {
  if (getCliVersionOverride("codex")) return "override";
  if (getSafeEnvValue(CODEX_VERSION_OVERRIDE_ENV, SAFE_HEADER_TOKEN_PATTERN)) return "override";
  return codexVersionSource;
}

function getSafeEnvValue(name: string, pattern: RegExp): string | null {
  const raw = process.env[name];
  if (typeof raw !== "string") return null;
  const normalized = raw.trim();
  if (!normalized || !pattern.test(normalized)) {
    return null;
  }
  return normalized;
}

function parseCodexReleaseTag(tagName: unknown): string | null {
  if (typeof tagName !== "string") return null;
  const stripped = tagName.trim().replace(/^rust-v/, "");
  const match = CODEX_DOTTED_TRIPLE_PATTERN.exec(stripped);
  return match ? match[0] : null;
}

function selectedObservedVersion(): string {
  if (cachedCodexVersion && Date.now() - registryObservedAt < CODEX_VERSION_CACHE_TTL_MS) {
    return cachedCodexVersion;
  }
  if (versionCache && Date.now() - versionCache.fetchedAt < CODEX_VERSION_CACHE_TTL_MS) {
    return versionCache.version;
  }
  if (cachedCodexVersion && versionCache) {
    return registryObservedAt >= versionCache.fetchedAt ? cachedCodexVersion : versionCache.version;
  }
  return cachedCodexVersion ?? versionCache?.version ?? DEFAULT_CODEX_CLIENT_VERSION;
}

export function getCodexVersionObservation(): {
  version: string;
  source: "override" | "registry" | "github" | "default";
  stale: boolean;
  disagreement: boolean;
} {
  const override =
    getCliVersionOverride("codex") ||
    getSafeEnvValue(CODEX_VERSION_OVERRIDE_ENV, SAFE_HEADER_TOKEN_PATTERN);
  if (override) return { version: override, source: "override", stale: false, disagreement: false };
  const now = Date.now();
  const registryFresh =
    !!cachedCodexVersion && now - registryObservedAt < CODEX_VERSION_CACHE_TTL_MS;
  const githubFresh = !!versionCache && now - versionCache.fetchedAt < CODEX_VERSION_CACHE_TTL_MS;
  const useRegistry =
    registryFresh ||
    (!githubFresh &&
      !!cachedCodexVersion &&
      (!versionCache || registryObservedAt >= versionCache.fetchedAt));
  const source = useRegistry ? "registry" : versionCache ? "github" : "default";
  return {
    version: selectedObservedVersion(),
    source,
    stale: source === "registry" ? !registryFresh : source === "github" ? !githubFresh : true,
    disagreement: !!(registryFresh && githubFresh && cachedCodexVersion !== versionCache?.version),
  };
}

async function fetchCodexReleaseTag(
  fetchImpl: FetchLike,
  parentSignal?: AbortSignal,
  parentDeadline?: number
): Promise<string | null> {
  const controller = new AbortController();
  const deadline = Math.min(
    parentDeadline ?? Infinity,
    performance.now() + CODEX_VERSION_FETCH_TIMEOUT_MS
  );
  const timeoutId = setTimeout(() => controller.abort(), Math.max(0, deadline - performance.now()));
  const signal = parentSignal
    ? AbortSignal.any([parentSignal, controller.signal])
    : controller.signal;
  try {
    const response = await boundedCodexOperation(
      fetchImpl(CODEX_RELEASE_URL, {
        headers: {
          Accept: "application/json",
          "User-Agent": "OmniRoute-CodexVersion/1.0",
        },
        signal,
        redirect: "error",
      }),
      signal,
      true
    );
    if (performance.now() >= deadline || signal.aborted) {
      void response.body?.cancel().catch(() => {});
      checkCodexDeadline(signal, deadline);
    }
    if (!response.ok) {
      void response.body?.cancel().catch(() => {}); // Do not await an uncooperative peer.
      return null;
    }
    const payload = (await boundedCodexOperation(
      readCodexVersionMetadata(response, signal, deadline),
      signal
    )) as {
      tag_name?: unknown;
      prerelease?: unknown;
      draft?: unknown;
    };
    checkCodexDeadline(signal, deadline);
    if (payload?.prerelease !== false || payload?.draft !== false) return null;
    return parseCodexReleaseTag(payload?.tag_name);
  } catch {
    return null;
  } finally {
    clearTimeout(timeoutId);
  }
}

/**
 * Refresh the GitHub stable release observation. A valid latest tag replaces
 * the previous observation, including a rollback; failures retain it. npm's
 * fresh latest tag is authoritative for the advertised npm CLI version.
 */
export function resolveCodexClientVersion(
  fetchImpl: FetchLike = fetch,
  parentSignal?: AbortSignal,
  parentDeadline?: number,
  isCurrent?: () => boolean
): Promise<string> {
  const now = Date.now();
  if (versionCache && now - versionCache.fetchedAt < CODEX_VERSION_CACHE_TTL_MS) {
    return Promise.resolve(versionCache.version);
  }
  if (versionInFlight) return versionInFlight;

  const generation = githubGeneration;
  const registryAtStart = registryGeneration;
  const publicationAtStart = registryPublication;
  const current = (async () => {
    const fetched = await fetchCodexReleaseTag(fetchImpl, parentSignal, parentDeadline);
    if (
      generation !== githubGeneration ||
      registryAtStart !== registryGeneration ||
      publicationAtStart !== registryPublication ||
      isCurrent?.() === false ||
      parentSignal?.aborted ||
      (parentDeadline !== undefined && performance.now() >= parentDeadline)
    )
      return getCachedCodexClientVersion();
    if (fetched) {
      versionCache = { fetchedAt: Date.now(), version: fetched };
      versionLookupFailedAt = 0;
    } else {
      versionLookupFailedAt = Date.now();
    }
    return getCachedCodexClientVersion();
  })();
  versionInFlight = current;
  void current.finally(() => {
    if (versionInFlight === current) versionInFlight = null;
  });
  return current;
}

export function getCachedCodexClientVersion(): string {
  return versionCache?.version ?? DEFAULT_CODEX_CLIENT_VERSION;
}

export function seedCodexClientVersionCache(version: string, fetchedAt = Date.now()): void {
  if (!CODEX_DOTTED_TRIPLE_PATTERN.test(version)) {
    throw new TypeError(`Invalid Codex client version: ${version}`);
  }
  githubGeneration += 1;
  versionCache = { fetchedAt, version };
  versionInFlight = null;
}

export function clearCodexClientVersionCache(): void {
  githubGeneration += 1;
  versionCache = null;
  versionInFlight = null;
  versionLookupFailedAt = 0;
}

export function getCodexClientVersion(): string {
  const override =
    getCliVersionOverride("codex") ||
    getSafeEnvValue(CODEX_VERSION_OVERRIDE_ENV, SAFE_HEADER_TOKEN_PATTERN);
  if (override) return override;
  const now = Date.now();
  // Refresh expired caches too: long-lived inference traffic may never invoke
  // model discovery again. Return the last known version while refreshing.
  if (
    canStartBackgroundRefresh() &&
    !process.env.NODE_TEST_CONTEXT &&
    (!cachedCodexVersion || now - registryObservedAt >= CODEX_VERSION_CACHE_TTL_MS) &&
    (!versionCache || now - versionCache.fetchedAt >= CODEX_VERSION_CACHE_TTL_MS) &&
    !versionInFlight &&
    !codexVersionRefresh &&
    now - versionLookupFailedAt >= CODEX_VERSION_RETRY_AFTER_FAILURE_MS
  ) {
    void resolveCodexClientVersion();
  }
  return selectedObservedVersion();
}

function checkCodexDeadline(signal: AbortSignal, deadline: number): void {
  signal.throwIfAborted();
  if (performance.now() >= deadline) throw new Error("Codex version metadata deadline exceeded");
}

/** Bound metadata body reads as well as the connection. */
async function readCodexVersionMetadata(
  response: Response,
  signal: AbortSignal,
  deadline: number
): Promise<unknown> {
  if (!response.body) throw new Error("Empty Codex version metadata");
  const reader = response.body.getReader();
  const cancel = () => {
    void reader.cancel().catch(() => {});
  };
  signal.addEventListener("abort", cancel, { once: true });
  const decoder = new TextDecoder();
  let text = "";
  let bytes = 0;
  try {
    if (signal.aborted) cancel();
    checkCodexDeadline(signal, deadline);
    while (true) {
      checkCodexDeadline(signal, deadline);
      const { done, value } = await reader.read();
      checkCodexDeadline(signal, deadline);
      if (done) break;
      bytes += value.byteLength;
      if (bytes > CODEX_VERSION_METADATA_MAX_BYTES) {
        cancel();
        throw new Error("Codex version metadata is too large");
      }
      text += decoder.decode(value, { stream: true });
    }
    checkCodexDeadline(signal, deadline);
    return JSON.parse(text + decoder.decode());
  } catch (error) {
    cancel();
    throw error;
  } finally {
    signal.removeEventListener("abort", cancel);
    reader.releaseLock();
  }
}

function boundedCodexOperation<T>(
  operation: Promise<T>,
  signal: AbortSignal,
  cancelLateResponse = false
): Promise<T> {
  return new Promise<T>((resolve, reject) => {
    const abort = () => reject(signal.reason);
    if (signal.aborted) {
      void operation.then(
        (value) => {
          if (cancelLateResponse && value instanceof Response)
            void value.body?.cancel().catch(() => {});
        },
        () => {}
      );
      abort();
      return;
    }
    signal.addEventListener("abort", abort, { once: true });
    operation
      .then((value) => {
        if (signal.aborted && cancelLateResponse && value instanceof Response)
          void value.body?.cancel().catch(() => {});
        resolve(value);
      }, reject)
      .finally(() => signal.removeEventListener("abort", abort));
  });
}

/** Refresh the validated registry version, sharing one request across callers. */
export function refreshCodexClientVersion(fetchImpl: CodexClientVersionFetch): Promise<string> {
  const override =
    getCliVersionOverride("codex") ||
    getSafeEnvValue(CODEX_VERSION_OVERRIDE_ENV, SAFE_HEADER_TOKEN_PATTERN);
  if (override || Date.now() < codexVersionRefreshAt) {
    return Promise.resolve(getCodexClientVersion());
  }
  if (codexVersionRefresh) return codexVersionRefresh;
  const generation = registryGeneration;
  codexVersionRefresh = (async () => {
    let refreshAfter = CODEX_VERSION_RETRY_MS;
    const deadline = performance.now() + 5_000;
    const signal = AbortSignal.timeout(5_000);
    try {
      const response = await boundedCodexOperation(
        fetchImpl(CODEX_VERSION_METADATA_URL, {
          method: "GET",
          headers: { Accept: "application/json" },
          signal,
          redirect: "error",
          allowRedirect: false,
          guard: "public-only",
          pinDns: true,
          retry: false,
        }),
        signal,
        true
      );
      if (generation !== registryGeneration) {
        void response.body?.cancel().catch(() => {});
        return getCodexClientVersion();
      }
      if (performance.now() >= deadline || signal.aborted) {
        void response.body?.cancel().catch(() => {});
        checkCodexDeadline(signal, deadline);
      }
      if (response.ok) {
        const parsed = codexVersionMetadataSchema.safeParse(
          await boundedCodexOperation(readCodexVersionMetadata(response, signal, deadline), signal)
        );
        checkCodexDeadline(signal, deadline);
        if (generation !== registryGeneration) return getCodexClientVersion();
        if (parsed.success) {
          cachedCodexVersion = parsed.data.version;
          registryPublication += 1;
          registryObservedAt = Date.now();
          codexVersionSource = "registry";
          refreshAfter = CODEX_VERSION_CACHE_TTL_MS;
        } else {
          reportCodexVersionFallback("registry metadata did not match the expected shape");
        }
      } else {
        void response.body?.cancel().catch(() => {}); // Best-effort cleanup must not delay inference.
        reportCodexVersionFallback(`registry responded with HTTP ${response.status}`);
      }
    } catch (error) {
      if (generation !== registryGeneration) return getCodexClientVersion();
      reportCodexVersionFallback(`registry request failed: ${describeError(error)}`);
    }
    if (generation !== registryGeneration) return selectedObservedVersion();
    if (
      refreshAfter === CODEX_VERSION_RETRY_MS &&
      !signal.aborted &&
      performance.now() < deadline
    ) {
      await boundedCodexOperation(
        resolveCodexClientVersion(fetch, signal, deadline, () => generation === registryGeneration),
        signal
      ).catch(() => {});
    }
    if (generation !== registryGeneration) return selectedObservedVersion();
    codexVersionRefreshAt = Date.now() + refreshAfter;
    return selectedObservedVersion();
  })();
  const current = codexVersionRefresh;
  void current.finally(() => {
    if (codexVersionRefresh === current) codexVersionRefresh = null;
  });
  return current;
}

export async function prepareCodexInferenceVersion(signal?: AbortSignal | null): Promise<void> {
  signal?.throwIfAborted();
  const observation = getCodexVersionObservation();
  const registryFresh =
    cachedCodexVersion !== null && Date.now() - registryObservedAt < CODEX_VERSION_CACHE_TTL_MS;
  const retryDeferred = !codexVersionRefresh && Date.now() < codexVersionRefreshAt;
  const refresh = refreshCodexClientVersion(async (url, options) => {
    const { safeOutboundFetch } = await import("@/shared/network/safeOutboundFetch");
    return safeOutboundFetch(url, options);
  });
  if (observation.source === "override" || registryFresh || retryDeferred) {
    void refresh;
    return;
  }
  // The refresh is shared: a cancelled caller must not cancel other waiters. Bound
  // its own wait independently, including uncooperative transport/body implementations.
  const deadline = AbortSignal.timeout(5_000);
  const waitSignal = signal ? AbortSignal.any([signal, deadline]) : deadline;
  let onAbort: (() => void) | undefined;
  try {
    await Promise.race([
      refresh,
      new Promise<void>((resolve, reject) => {
        onAbort = () => {
          if (signal?.aborted) reject(signal.reason);
          else resolve();
        };
        if (waitSignal.aborted) onAbort();
        else waitSignal.addEventListener("abort", onAbort, { once: true });
      }),
    ]);
  } finally {
    if (onAbort) waitSignal.removeEventListener("abort", onAbort);
  }
  signal?.throwIfAborted();
}

export function resetCodexClientVersionCacheForTests(): void {
  registryGeneration += 1;
  cachedCodexVersion = null;
  registryObservedAt = 0;
  codexVersionRefreshAt = 0;
  codexVersionRefresh = null;
  codexVersionSource = "fallback";
}

/**
 * Which layer produced `getCodexClientVersion()` right now. Resolution is
 * dashboard override -> `CODEX_CLIENT_VERSION` env -> selected registry or
 * GitHub observation ("discovered") -> the captured default.
 * Side-effect free: unlike getCodexClientVersion() it never starts a refresh.
 */
export function getCodexAdvertisedVersionSource(): CliVersionSource {
  if (getCliVersionOverride("codex")) return "settings";
  if (getSafeEnvValue(CODEX_VERSION_OVERRIDE_ENV, SAFE_HEADER_TOKEN_PATTERN)) return "env";
  const observation = getCodexVersionObservation();
  return observation.source === "default" ? "default" : "discovered";
}

/**
 * Extract the version a caller reported for diagnostics. Inference uses the
 * gateway version rather than this value. The official CLI sends it in
 * User-Agent, e.g.
 *   codex_cli_rs/0.154.0 (Mac OS 26.6.2; arm64) ...
 *   codex_exec/0.154.0 (Mac OS 26.6.2; arm64) xterm-256color (codex_exec; 0.154.0)
 * Some clients also send a `version` header. Returns null when none is usable.
 */
const CODEX_CLIENT_VERSION_IN_UA_PATTERN = /(?:codex[-_][A-Za-z0-9_]*|codex-cli)\/(\d+\.\d+\.\d+)/i;

export function getCodexClientVersionFromHeaders(
  clientHeaders?: Record<string, string> | null
): string | null {
  if (!clientHeaders) return null;

  const pick = (name: string): string | null => {
    const direct = clientHeaders[name];
    if (typeof direct === "string" && direct.trim()) return direct.trim();
    const lower = name.toLowerCase();
    for (const [k, v] of Object.entries(clientHeaders)) {
      if (k.toLowerCase() === lower && typeof v === "string" && v.trim()) {
        return v.trim();
      }
    }
    return null;
  };

  const fromVersionHeader = pick("version");
  if (fromVersionHeader && SAFE_HEADER_TOKEN_PATTERN.test(fromVersionHeader)) {
    return fromVersionHeader;
  }

  const userAgent = pick("user-agent");
  if (!userAgent) return null;

  const match = CODEX_CLIENT_VERSION_IN_UA_PATTERN.exec(userAgent);
  if (!match) return null;

  const version = match[1];
  return SAFE_HEADER_TOKEN_PATTERN.test(version) ? version : null;
}

/**
 * The version to advertise on the chatgpt.com/backend-api inference face.
 *
 * The version advertised for inference matches discovery: an explicit dashboard
 * override, then CODEX_CLIENT_VERSION, then the latest known stable release,
 * and finally the built-in fallback. An explicit operator pin can therefore
 * intentionally be older than the latest release. Caller-reported versions do
 * not override the gateway's choice.
 */
export function resolveCodexAdvertisedVersion(
  clientHeaders?: Record<string, string> | null
): string {
  // Caller versions describe the caller, not the version selected for the gateway.
  // Explicit operator overrides remain authoritative for intentional compatibility pins.
  void clientHeaders;
  return getCodexClientVersion();
}

export function getCodexUserAgent(versionOverride?: string | null): string {
  const override = getSafeEnvValue(CODEX_USER_AGENT_OVERRIDE_ENV, SAFE_HEADER_VALUE_PATTERN);
  if (override) {
    return override;
  }

  const version =
    versionOverride && SAFE_HEADER_TOKEN_PATTERN.test(versionOverride)
      ? versionOverride
      : getCodexClientVersion();

  return `codex-cli/${version} (${DEFAULT_CODEX_USER_AGENT_PLATFORM}; ${DEFAULT_CODEX_USER_AGENT_ARCH})`;
}

export function getCodexDefaultHeaders(version = getCodexClientVersion()): Record<string, string> {
  return {
    Version: version,
    "Openai-Beta": "responses_websockets=2026-02-06",
    "User-Agent": getCodexUserAgent(version),
  };
}

export function getCodexCliRsHeaders(): Record<string, string> {
  return buildCodexCliRsHeaders(getCodexClientVersion());
}

/**
 * Identity for the credential face (auth.openai.com: token exchange / refresh).
 * The real Codex client sends only `originator` + `User-Agent` on that face
 * (codex-rs login/default_client.rs default_headers()); the `Version` header
 * gate exists only on the chatgpt.com/backend-api inference face, so it is
 * deliberately omitted here. Mirrors sub2api v0.1.178
 * ApplyCodexCanonicalAuthIdentity.
 */
export function getCodexAuthIdentityHeaders(): Record<string, string> {
  return {
    "User-Agent": getCodexUserAgent(),
    originator: CODEX_CLI_RS_ORIGINATOR,
  };
}

/**
 * Canonical Codex CLI identity for server-initiated calls against the
 * chatgpt.com/backend-api face that are not tied to one end-client request
 * (usage / quota / models manifest / reset-credits). Same UA/version chain as
 * inference so these calls do not show up upstream as anonymous half-identities.
 */
export function getCodexBackendIdentityHeaders(): Record<string, string> {
  const version = getCodexClientVersion();
  return {
    "User-Agent": getCodexUserAgent(version),
    originator: CODEX_CLI_RS_ORIGINATOR,
    Version: version,
  };
}

export function normalizeCodexSessionId(value: unknown): string | null {
  if (typeof value !== "string") return null;
  const normalized = value.trim();
  return SAFE_CODEX_SESSION_ID_PATTERN.test(normalized) ? normalized : null;
}
