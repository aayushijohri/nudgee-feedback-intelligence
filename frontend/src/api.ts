import type { AnalyzeResponse, ApiErrorPayload, HealthResponse, RequestedMode } from "./types";

const DEV_API_BASE_URL = "http://127.0.0.1:8000";
const PROD_API_BASE_URL = "https://nudgee-feedback-backend.vercel.app";

const rawApiBaseUrl = import.meta.env.VITE_API_BASE_URL?.trim();
export const API_BASE_URL = (
  rawApiBaseUrl || (import.meta.env.PROD ? PROD_API_BASE_URL : DEV_API_BASE_URL)
).replace(/\/+$/, "");

export class ApiRequestError extends Error {
  errorCode: string;
  details?: string | null;
  statusCode: number;
  attemptedProviders: string[];

  constructor(
    message: string,
    errorCode: string,
    statusCode: number,
    details?: string | null,
    attemptedProviders: string[] = []
  ) {
    super(message);
    this.name = "ApiRequestError";
    this.errorCode = errorCode;
    this.statusCode = statusCode;
    this.details = details;
    this.attemptedProviders = attemptedProviders;
  }
}

export async function fetchHealth(): Promise<HealthResponse> {
  const response = await fetch(`${API_BASE_URL}/health`, {
    method: "GET",
    headers: { Accept: "application/json" },
  });

  if (!response.ok) {
    throw new ApiRequestError(
      "Unable to reach the Nudgee Feedback Intelligence backend.",
      "health_check_failed",
      response.status
    );
  }

  return (await response.json()) as HealthResponse;
}

export async function analyzeTranscript(
  transcript: string,
  mode: RequestedMode = "auto"
): Promise<AnalyzeResponse> {
  const response = await fetch(`${API_BASE_URL}/analyze`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Accept: "application/json",
    },
    body: JSON.stringify({ transcript, mode }),
  });

  const payload = (await response.json().catch(() => null)) as
    | AnalyzeResponse
    | ApiErrorPayload
    | null;

  if (!response.ok) {
    const err = payload as ApiErrorPayload | null;
    throw new ApiRequestError(
      err?.message || `Analysis failed with status ${response.status}.`,
      err?.error_code || "request_failed",
      response.status,
      err?.details,
      err?.attempted_providers ?? []
    );
  }

  return payload as AnalyzeResponse;
}
