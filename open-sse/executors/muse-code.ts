import { DefaultExecutor } from "./default.ts";
import { buildErrorBody } from "../utils/error.ts";
import {
  isMuseSubscriptionEntitlementError,
  MUSE_SUBSCRIPTION_ENTITLEMENT_CODE,
  MUSE_SUBSCRIPTION_ENTITLEMENT_MESSAGE,
} from "../utils/museSubscriptionEntitlement.ts";

type JsonRecord = Record<string, unknown>;

function asRecord(value: unknown): JsonRecord | null {
  return value && typeof value === "object" && !Array.isArray(value) ? (value as JsonRecord) : null;
}

/**
 * Muse Code uses the normal OpenAI-compatible executor for inference, with a
 * request-scoped subscription-denial projection and a 24h prompt-cache retention
 * window. The generic executor intentionally strips the retention field for
 * strict upstreams, so restore it only on the Muse Code route after generic
 * sanitisation (#13634).
 *
 * Credential remint stays on the centralized path: DefaultExecutor
 * refreshCredentials → getAccessToken → refreshMuseCodeToken (remint from the
 * durable `dca:` token, with race dedup). No override here on purpose.
 */
export class MuseCodeExecutor extends DefaultExecutor {
  constructor() {
    super("muse-code");
  }

  async execute(input: Parameters<DefaultExecutor["execute"]>[0]) {
    const result = await super.execute(input);
    if (result.response.status !== 403) return result;
    const text = await result.response.clone().text();
    if (!isMuseSubscriptionEntitlementError(this.provider, 403, text)) return result;
    // Project only the entitlement diagnosis, never provider-controlled details or retry hints.
    const body = buildErrorBody(403, MUSE_SUBSCRIPTION_ENTITLEMENT_MESSAGE, undefined, {
      code: MUSE_SUBSCRIPTION_ENTITLEMENT_CODE,
      type: "permission_error",
    });
    return {
      ...result,
      response: new Response(JSON.stringify(body), {
        status: 403,
        headers: { "Content-Type": "application/json" },
      }),
    };
  }

  transformRequest(
    model: string,
    body: unknown,
    stream: boolean,
    credentials: Parameters<DefaultExecutor["transformRequest"]>[3]
  ): unknown {
    const original = asRecord(body);
    const requestedRetention =
      typeof original?.prompt_cache_retention === "string"
        ? original.prompt_cache_retention
        : "24h";
    const cleaned = super.transformRequest(model, body, stream, credentials);
    const record = asRecord(cleaned);
    if (!record) return cleaned;

    return {
      ...record,
      prompt_cache_retention: requestedRetention,
    };
  }
}

export default MuseCodeExecutor;
