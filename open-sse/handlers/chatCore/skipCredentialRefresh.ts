import { isNoAuthProviderKey } from "@/shared/utils/noAuthProviders";
import { isOpencodeFreeTierRefusalForProvider } from "../../executors/opencodeGeoBlock.ts";
import { classifyProviderSafetyError } from "../../utils/providerSafety.ts";
import { extractJsonErrorFields } from "../../utils/tencentEnvelope.ts";

/**
 * True when a 401/403 from `provider` cannot be cured by refreshing credentials.
 *
 * - A no-auth provider holds nothing to refresh: each attempt fails after its
 *   retries, and repeated failures open the provider-wide refresh breaker.
 * - A refusal scoped to the request (same verdict from every account) says nothing
 *   about the token, so a refresh only adds latency before the same answer.
 *
 * The body is read from a clone so the caller can still consume the response.
 */
export async function shouldSkipCredentialRefresh(
  provider: string | null | undefined,
  response: Response
): Promise<boolean> {
  if (isNoAuthProviderKey(provider)) return true;
  if (!provider) return false;

  const bodyText = await response
    .clone()
    .text()
    .catch(() => null);
  if (bodyText !== null) {
    try {
      const fields = extractJsonErrorFields(JSON.parse(bodyText));
      if (
        classifyProviderSafetyError({
          status: response.status,
          code: fields.errorCode,
          type: fields.errorType,
          message: fields.message,
        })
      ) {
        return true;
      }
    } catch {
      // Non-JSON bodies retain the existing provider-specific handling below.
    }
  }

  if (!provider.toLowerCase().startsWith("opencode")) return false;
  return isOpencodeFreeTierRefusalForProvider(provider, response.status, bodyText);
}
