import { isNoAuthProviderKey } from "@/shared/utils/noAuthProviders";
import { isOpencodeFreeTierRefusalForProvider } from "../../executors/opencodeGeoBlock.ts";
import { PROVIDER_SAFETY_ERROR_CODES } from "../../utils/providerSafety.ts";

/**
 * True when a 401/403 from `provider` cannot be cured by refreshing credentials.
 *
 * - A no-auth provider holds nothing to refresh: each attempt fails after its
 *   retries, and repeated failures open the provider-wide refresh breaker.
 * - A refusal scoped to the request (same verdict from every account) says nothing
 *   about the token, so a refresh only adds latency before the same answer.
 * - An explicit safety-code 403 is a refusal, not evidence of a stale token.
 *   Skipping refresh is independent of the opt-in terminal-routing policy.
 *
 * The body is read from a clone so the caller can still consume the response.
 */
export async function shouldSkipCredentialRefresh(
  provider: string | null | undefined,
  response: Response
): Promise<boolean> {
  if (isNoAuthProviderKey(provider)) return true;
  const isOpencode = Boolean(provider?.toLowerCase().startsWith("opencode"));
  if (response.status !== 403 && !isOpencode) return false;
  let bodyText: string;
  try {
    bodyText = await response.clone().text();
  } catch {
    return false;
  }
  if (response.status === 403) {
    try {
      const payload = JSON.parse(bodyText) as {
        error?: { code?: unknown };
        response?: { error?: { code?: unknown } };
      } | null;
      // An explicit root error wins over a nested Responses error.
      // Never infer safety from quoted prose.
      const error = payload?.error ?? payload?.response?.error;
      if (typeof error?.code === "string" && PROVIDER_SAFETY_ERROR_CODES.has(error.code)) {
        // Terminal routing/public projection remain opt-in. Refreshing cannot
        // cure an explicit refusal, regardless of that routing feature flag.
        return true;
      }
    } catch {
      // Non-JSON errors retain their existing authentication handling.
    }
  }
  return isOpencodeFreeTierRefusalForProvider(provider, response.status, bodyText);
}
