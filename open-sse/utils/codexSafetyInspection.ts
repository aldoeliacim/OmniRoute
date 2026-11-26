import { isProviderSafetyRefusalBody } from "./providerSafety.ts";
import { errorResponse } from "./error.ts";
import { inheritCodexResponseFence } from "../services/codexAccount/fences.ts";

const RESPONSE_STATE_KEY = Symbol.for("omniroute.codexSafetyInspection.responseState.v1");
const responseHolder = globalThis as typeof globalThis & {
  [RESPONSE_STATE_KEY]?: {
    has: (value: Response) => boolean;
    create: () => Response;
    inherit: (source: Response, target: Response) => Response;
  };
};
const responseState = (responseHolder[RESPONSE_STATE_KEY] ??= (() => {
  const responses = new WeakSet<Response>();
  return {
    has: (value: Response) => responses.has(value),
    create: () => {
      const local = errorResponse(403, "Upstream error could not be inspected");
      responses.add(local);
      return local;
    },
    inherit: (source: Response, target: Response) => {
      if (responses.has(source)) responses.add(target);
      return target;
    },
  };
})());

function indeterminate(response: Response): Inspection {
  const local = responseState.create();
  inheritCodexResponseFence(response, local);
  return { kind: "indeterminate", response: local };
}

export function isCodexInspectionIndeterminate(response: unknown): boolean {
  return response instanceof Response && responseState.has(response);
}

export function inheritCodexInspectionIndeterminate(source: Response, target: Response): Response {
  return responseState.inherit(source, target);
}

const MAX_BYTES = 64 * 1024;
const TIMEOUT_MS = 5_000;
// Share admission across duplicate module graphs in the same JS realm. This
// counter carries no response classification or authority.
const MAX_ACTIVE_INSPECTIONS = 16;
// Availability lease, not proof of source retirement. A hostile in-process
// stream can outlive it; this limits admission rate, not total source work.
const QUARANTINE_MS = 1_000;
const ADMISSION_KEY = Symbol.for("omniroute.codexSafetyInspection.admission.v1");
const admissionGlobal = globalThis as typeof globalThis & { [ADMISSION_KEY]?: { active: number } };
const admission = (admissionGlobal[ADMISSION_KEY] ??= { active: 0 });

type Inspection =
  | { kind: "safety" | "ordinary"; response: Response }
  | { kind: "indeterminate"; response: Response };

/** Own the original error body; incomplete inspection never authorizes replay. */
export async function inspectCodexSafetyResponse(
  response: Response,
  options: { timeoutMs?: number; signal?: AbortSignal } = {}
): Promise<Inspection> {
  if (options.signal?.aborted) {
    if (!response.bodyUsed && !response.body?.locked)
      void response.body?.cancel(options.signal.reason).catch(() => {});
    throw options.signal.reason;
  }
  const declared = Number(response.headers.get("content-length"));
  if (declared > MAX_BYTES || response.bodyUsed || response.body?.locked) {
    if (!response.bodyUsed && !response.body?.locked) void response.body?.cancel().catch(() => {});
    return indeterminate(response);
  }
  if (!response.body) return { kind: "ordinary", response };
  if (admission.active >= MAX_ACTIVE_INSPECTIONS) {
    console.warn(
      "[CODEX] Error inspection admission saturated in this JS realm; refusing uninspected response without replay"
    );
    void response.body.cancel().catch(() => {});
    return indeterminate(response);
  }
  const reader = response.body.getReader();
  admission.active++;
  const chunks: Uint8Array[] = [];
  let total = 0;
  const end = performance.now() + (options.timeoutMs ?? TIMEOUT_MS);
  let timer: ReturnType<typeof setTimeout> | undefined;
  let onAbort: (() => void) | undefined;
  const interrupted = new Promise<"deadline" | "abort">((resolve) => {
    timer = setTimeout(() => resolve("deadline"), Math.max(0, end - performance.now()));
    if (options.signal) {
      onAbort = () => resolve("abort");
      options.signal.addEventListener("abort", onAbort, { once: true });
    }
  });
  let finished = false;
  try {
    while (true) {
      if (options.signal?.aborted) throw options.signal.reason;
      if (performance.now() >= end) return indeterminate(response);
      const part = await Promise.race([reader.read(), interrupted]);
      if (part === "abort") throw options.signal?.reason;
      if (part === "deadline" || performance.now() >= end) return indeterminate(response);
      if (part.done) {
        finished = true;
        break;
      }
      total += part.value.byteLength;
      if (total > MAX_BYTES) return indeterminate(response);
      chunks.push(Uint8Array.from(part.value));
    }
    const bytes = new Uint8Array(total);
    let at = 0;
    for (const chunk of chunks) {
      bytes.set(chunk, at);
      at += chunk.length;
    }
    if (performance.now() >= end) return indeterminate(response);
    const restored = inheritCodexResponseFence(
      response,
      new Response(bytes, {
        status: response.status,
        statusText: response.statusText,
        headers: response.headers,
      })
    );
    const kind = isProviderSafetyRefusalBody(response.status, new TextDecoder().decode(bytes))
      ? "safety"
      : "ordinary";
    if (performance.now() >= end) return indeterminate(response);
    return { kind, response: restored };
  } catch {
    if (options.signal?.aborted) throw options.signal.reason;
    return indeterminate(response);
  } finally {
    clearTimeout(timer);
    if (onAbort) options.signal?.removeEventListener("abort", onAbort);
    if (finished) {
      try {
        reader.releaseLock();
      } finally {
        admission.active--;
      }
    } else {
      // Cancellation settlement does not prove the source pull stopped. Expire
      // the admission lease for availability, not as a retirement receipt.
      try {
        void reader.cancel().catch(() => {});
      } catch {
        /* best-effort cancellation */
      }
      try {
        reader.releaseLock();
      } catch {
        /* no further reads will be issued */
      }
      console.warn(
        "[CODEX] Error inspection source retirement unverified; admission lease expires in 1000ms"
      );
      const expiry = setTimeout(() => {
        admission.active--;
      }, QUARANTINE_MS);
      expiry.unref?.();
    }
  }
}
