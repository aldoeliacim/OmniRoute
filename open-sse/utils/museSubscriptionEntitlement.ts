export const MUSE_SUBSCRIPTION_ENTITLEMENT_CODE = "muse_subscription_client_only";
export const MUSE_SUBSCRIPTION_ENTITLEMENT_MESSAGE =
  "Muse Code subscriptions cover requests from the Muse Code client only. " +
  "This request is not entitled to use the subscription through OmniRoute.";

/** The subscription's client restriction is not a token, quota or safety failure. */
export function isMuseSubscriptionEntitlementError(
  provider: string | null | undefined,
  status: number,
  body: unknown
): boolean {
  if (provider !== "muse-code" || status !== 403) return false;
  let value = body;
  if (typeof value === "string") {
    try {
      value = JSON.parse(value);
    } catch {
      // A plain-text denial has no separate structured code/type to preserve.
      value = { message: value };
    }
  }
  if (!value || typeof value !== "object" || Array.isArray(value)) return false;
  const record = value as Record<string, unknown>;
  const error = record.error ?? record;
  if (!error || typeof error !== "object" || Array.isArray(error)) return false;
  const fields = error as Record<string, unknown>;
  // An unrelated explicit code (including every safety stop) always keeps its semantics.
  if (
    fields.code === "client_attestation_denied" ||
    fields.code === MUSE_SUBSCRIPTION_ENTITLEMENT_CODE
  )
    return fields.type === undefined || fields.type === "permission_error";
  if (fields.code !== undefined && fields.code !== null && fields.code !== "") return false;
  if (fields.type !== undefined && fields.type !== "permission_error") return false;
  return (
    typeof fields.message === "string" &&
    fields.message.includes(
      "Muse Code subscriptions cover requests from the Muse Code client only."
    )
  );
}
