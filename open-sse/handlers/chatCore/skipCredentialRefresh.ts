import {
  inspectCodexSafetyResponse,
  isCodexInspectionIndeterminate,
} from "../../utils/codexSafetyInspection.ts";
import { readResponseTextWithinCap } from "../../utils/responseBodyCap.ts";
import { isNoAuthProviderKey } from "@/shared/utils/noAuthProviders";
import { isOpencodeFreeTierRefusalForProvider } from "../../executors/opencodeGeoBlock.ts";
import { isMusePolicyRefusal } from "../../services/musePolicyRefusal.ts";
import { getM365FailureScope } from "../../services/m365ErrorPolicy.ts";
import { isProviderSafetyRefusalBody } from "../../utils/providerSafety.ts";
import {
  isAnthropicOAuthProvider,
  isAnthropicRequestNotAllowed,
} from "../../services/errorClassifier.ts";

export async function inspectCredentialRefresh(
  provider: string | null | undefined,
  response: Response,
  options: { timeoutMs?: number; signal?: AbortSignal } = {}
): Promise<{ response: Response; decision: "refresh" | "skip" | "indeterminate" }> {
  if (provider?.toLowerCase() === "codex" && response.status === 403) {
    if (isCodexInspectionIndeterminate(response)) return { response, decision: "indeterminate" };
    const result = await inspectCodexSafetyResponse(response, options);
    return {
      response: result.response,
      decision:
        result.kind === "ordinary"
          ? "refresh"
          : result.kind === "safety"
            ? "skip"
            : "indeterminate",
    };
  }
  return {
    response,
    decision: (await shouldSkipCredentialRefresh(provider, response)) ? "skip" : "refresh",
  };
}

/**
 * True when a 401/403 from `provider` cannot be cured by refreshing credentials.
 *
 * - A no-auth provider holds nothing to refresh: each attempt fails after its
 *   retries, and repeated failures open the provider-wide refresh breaker.
 * - A refusal scoped to the request (same verdict from every account) says nothing
 *   about the token, so a refresh only adds latency before the same answer.
 * - An explicit provider safety stop refuses the request's content; refreshing would
 *   re-send the refused conversation with a new token.
 * - A Claude OAuth 403 "Request not allowed" refuses this request, not the token: a refresh
 *   would rotate the refresh token and send the refused request into the enforcement again.
 *
 * The body is read from a clone so the caller can still consume the response.
 */
export async function shouldSkipCredentialRefresh(
  provider: string | null | undefined,
  response: Response
): Promise<boolean> {
  // A boolean cannot return the reconstructed body. Do not tee an untrusted
  // Codex 403: the unread original branch would retain an unbounded body.
  // Production callers use inspectCredentialRefresh to retain ordinary recovery.
  if (provider?.toLowerCase() === "codex" && response.status === 403) return true;
  if (isNoAuthProviderKey(provider)) return true;
  if (!provider) return false;
  const bodyText = await readResponseTextWithinCap(response.clone()).catch(() => null);
  if (bodyText !== null && isProviderSafetyRefusalBody(response.status, bodyText)) return true;
  if (provider.toLowerCase() === "muse-code" && isMusePolicyRefusal(response.status, bodyText))
    return true;
  // Claude OAuth 403 "Request not allowed" refuses this request, not the token (REQUEST_REJECTED).
  if (
    response.status === 403 &&
    bodyText !== null &&
    isAnthropicOAuthProvider(provider) &&
    isAnthropicRequestNotAllowed(bodyText)
  )
    return true;
  // Neither model nor account licence entitlements change by rotating the token.
  if (response.status === 403 && getM365FailureScope(provider, response.status, bodyText) !== null)
    return true;
  if (!provider.toLowerCase().startsWith("opencode")) return false;
  return isOpencodeFreeTierRefusalForProvider(provider, response.status, bodyText);
}
