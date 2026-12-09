import { buildErrorBody } from "./error.ts";
import { extractJsonErrorFields } from "./tencentEnvelope.ts";

export const MUSE_SUBSCRIPTION_ENTITLEMENT_CODE = "muse_subscription_client_only";
export const MUSE_SUBSCRIPTION_ENTITLEMENT_MESSAGE =
  "Muse Code subscriptions cover requests from the Muse Code client only. " +
  "This request is not entitled to use the subscription through OmniRoute.";

function parseMuseSubscriptionErrorBody(body: unknown): unknown {
  if (typeof body !== "string") return body;
  try {
    return JSON.parse(body);
  } catch {
    // A plain-text denial has no separate structured code/type to preserve.
    return { message: body };
  }
}

/** The subscription's client restriction is not a token, quota or safety failure. */
export function isMuseSubscriptionEntitlementError(
  provider: string | null | undefined,
  status: number,
  body: unknown
): boolean {
  if (provider !== "muse-code" || status !== 403) return false;
  const value = parseMuseSubscriptionErrorBody(body);
  if (!value || typeof value !== "object" || Array.isArray(value)) return false;
  const { message, errorCode: code, errorType: type } = extractJsonErrorFields(value);
  // Preserve canonical parent/nested fallbacks, not just the innermost error.
  if (type != null && type !== "" && type !== "permission_error") return false;
  if (code === "client_attestation_denied" || code === MUSE_SUBSCRIPTION_ENTITLEMENT_CODE)
    return true;
  if (code !== undefined && code !== null && code !== "") return false;
  return (
    typeof message === "string" &&
    message.includes("Muse Code subscriptions cover requests from the Muse Code client only.")
  );
}

/** Project an already admitted body only. This helper never reads or clones a Response. */
export function projectMuseSubscriptionEntitlement(
  provider: string,
  status: number,
  body: string
): string | null {
  if (!isMuseSubscriptionEntitlementError(provider, status, body)) return null;
  return JSON.stringify(
    buildErrorBody(403, MUSE_SUBSCRIPTION_ENTITLEMENT_MESSAGE, undefined, {
      code: MUSE_SUBSCRIPTION_ENTITLEMENT_CODE,
      type: "permission_error",
    })
  );
}
