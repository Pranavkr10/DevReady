import axios, { AxiosError } from "axios";

/**
 * Shared HTTP client. In development Vite proxies /api to FastAPI;
 * in production set VITE_API_BASE_URL to the deployed API origin + /api/v1.
 */
export const api = axios.create({
  baseURL: import.meta.env.VITE_API_BASE_URL ?? "/api/v1",
  timeout: 30_000,
  headers: { Accept: "application/json" },
});

/** Turns an Axios/FastAPI error into a sentence safe to show users. */
export function describeApiError(error: unknown): string {
  if (error instanceof AxiosError) {
    if (!error.response) return "Can't reach the DevReady API. Check that the backend is running.";
    const detail = (error.response.data as { detail?: unknown } | undefined)?.detail;
    if (typeof detail === "string") return detail;
    if (error.response.status === 422) return "The request was rejected as invalid.";
    return `The API responded with ${error.response.status}.`;
  }
  return error instanceof Error ? error.message : "Something went wrong.";
}
