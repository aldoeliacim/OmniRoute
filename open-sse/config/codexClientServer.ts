import { safeOutboundFetch } from "@/shared/network/safeOutboundFetch";
import { prepareCodexInferenceVersion as prepareWithFetch } from "./codexClient.ts";

/** Server-only transport adapter; version state remains owned by codexClient. */
export function prepareCodexInferenceVersion(signal?: AbortSignal | null): Promise<void> {
  return prepareWithFetch(safeOutboundFetch, signal);
}
