const DEFAULT_MAX_BYTES = 64 * 1024;
const DEFAULT_TIMEOUT_MS = 1_000;

export type BoundedErrorBodyResult =
  | { kind: "text"; text: string }
  | { kind: "overflow" | "timeout" | "aborted" | "unreadable" };

/**
 * Consume a response body under strict byte and wall-clock custody.
 * Partial bodies are never returned. The reader is cancelled on every early exit.
 */
export async function readBoundedErrorBody(
  response: Response,
  options: { maxBytes?: number; timeoutMs?: number; signal?: AbortSignal } = {}
): Promise<BoundedErrorBodyResult> {
  const maxBytes = options.maxBytes ?? DEFAULT_MAX_BYTES;
  const timeoutMs = options.timeoutMs ?? DEFAULT_TIMEOUT_MS;
  if (options.signal?.aborted) return { kind: "aborted" };

  let reader: ReadableStreamDefaultReader<Uint8Array> | undefined;
  let timer: ReturnType<typeof setTimeout> | undefined;
  let abortListener: (() => void) | undefined;
  try {
    const body = response.body;
    if (!body) return { kind: "unreadable" };
    reader = body.getReader();
    const deadline = new Promise<"timeout" | "aborted">((resolve) => {
      timer = setTimeout(() => resolve("timeout"), timeoutMs);
      if (options.signal) {
        abortListener = () => resolve("aborted");
        options.signal.addEventListener("abort", abortListener, { once: true });
      }
    });
    const chunks: Uint8Array[] = [];
    let total = 0;
    while (true) {
      const next = await Promise.race([reader.read(), deadline]);
      if (next === "timeout" || next === "aborted") {
        void reader.cancel().catch(() => undefined);
        return { kind: next };
      }
      if (next.done) break;
      total += next.value.byteLength;
      if (total > maxBytes) {
        void reader.cancel().catch(() => undefined);
        return { kind: "overflow" };
      }
      chunks.push(next.value);
    }
    const bytes = new Uint8Array(total);
    let offset = 0;
    for (const chunk of chunks) {
      bytes.set(chunk, offset);
      offset += chunk.byteLength;
    }
    return { kind: "text", text: new TextDecoder().decode(bytes) };
  } catch {
    return { kind: options.signal?.aborted ? "aborted" : "unreadable" };
  } finally {
    if (timer) clearTimeout(timer);
    if (abortListener && options.signal) options.signal.removeEventListener("abort", abortListener);
    try {
      reader?.releaseLock();
    } catch {
      // Releasing an already-cancelled disposable clone is best effort.
    }
  }
}
