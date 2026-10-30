import { coerceHistoricalToolCallArguments } from "./toolArguments.ts";

type JsonRecord = Record<string, unknown>;

function invalid(message: string, errorType: string): never {
  const error = new Error(message) as Error & { statusCode: number; errorType: string };
  error.statusCode = 400;
  error.errorType = errorType;
  throw error;
}

/** Validate a Responses input history before routing or executor repair can alter it. */
export function validateResponsesToolHistory(body: Record<string, unknown>): void {
  if (!Array.isArray(body.input)) return;

  const calls = new Set<string>();
  const outputs = new Set<string>();
  for (const value of body.input) {
    if (!value || typeof value !== "object" || Array.isArray(value)) continue;
    const item = value as JsonRecord;
    const callId = typeof item.call_id === "string" ? item.call_id.trim() : "";
    if (item.type === "function_call") {
      coerceHistoricalToolCallArguments(item.arguments, "");
      if (callId) calls.add(callId);
    } else if (item.type === "function_call_output" && callId) {
      outputs.add(callId);
    }
  }

  const hasPreviousResponse =
    typeof body.previous_response_id === "string" && body.previous_response_id.trim() !== "";
  if (!hasPreviousResponse && [...outputs].some((callId) => !calls.has(callId))) {
    invalid("Tool output does not match a local tool call", "invalid_tool_call_output");
  }
  if ([...calls].some((callId) => !outputs.has(callId))) {
    invalid("Historical tool call is missing its output", "invalid_tool_call_output");
  }
}
