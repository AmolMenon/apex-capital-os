/**
 * Single HTTP client for the Apex API (Phase 0).
 *
 * Replaces several divergent fetch helpers. There are no mock or demo
 * fallbacks: when the API fails the caller receives an ApiError and must
 * render an explicit error state.
 *
 * Tokens are kept in localStorage under one pair of keys. Phase 1 moves
 * sessions to httpOnly cookies (TARGET_ARCHITECTURE section 4.3).
 */

const RAW_API_URL = process.env.NEXT_PUBLIC_API_URL || "http://127.0.0.1:8000";
export const API_BASE_URL = RAW_API_URL.replace(/\/$/, "");

const ACCESS_TOKEN_KEY = "apex_access_token";
const REFRESH_TOKEN_KEY = "apex_refresh_token";

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
    public code?: string,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

export interface TokenPair {
  access_token: string;
  refresh_token: string;
  token_type?: string;
}

const hasWindow = () => typeof window !== "undefined";

export const tokenStore = {
  getAccess: (): string | null => (hasWindow() ? localStorage.getItem(ACCESS_TOKEN_KEY) : null),
  getRefresh: (): string | null => (hasWindow() ? localStorage.getItem(REFRESH_TOKEN_KEY) : null),
  set(tokens: TokenPair) {
    if (!hasWindow()) return;
    localStorage.setItem(ACCESS_TOKEN_KEY, tokens.access_token);
    localStorage.setItem(REFRESH_TOKEN_KEY, tokens.refresh_token);
  },
  clear() {
    if (!hasWindow()) return;
    localStorage.removeItem(ACCESS_TOKEN_KEY);
    localStorage.removeItem(REFRESH_TOKEN_KEY);
  },
};

/** Turn FastAPI error bodies ({detail: string | {code, message} | validation[]}) into an ApiError. */
async function toApiError(response: Response): Promise<ApiError> {
  let message = response.statusText || `Request failed (${response.status})`;
  let code: string | undefined;
  try {
    const body: unknown = await response.json();
    const detail = (body as { detail?: unknown })?.detail;
    const problemCode = (body as { code?: unknown })?.code;
    if (typeof problemCode === "string") code = problemCode; // RFC 7807 problem (v2 API)
    const problemTitle = (body as { title?: unknown })?.title;
    if (typeof problemTitle === "string" && !detail) message = problemTitle;
    if (typeof detail === "string") {
      message = detail;
    } else if (Array.isArray(detail)) {
      message = detail
        .map((d) => (typeof d === "object" && d && "msg" in d ? String((d as { msg: unknown }).msg) : String(d)))
        .join("; ");
    } else if (detail && typeof detail === "object") {
      const d = detail as { code?: unknown; message?: unknown };
      if (typeof d.message === "string") message = d.message;
      if (typeof d.code === "string") code = d.code;
    }
  } catch {
    // non-JSON body: keep the status text
  }
  return new ApiError(response.status, message, code);
}

let refreshInFlight: Promise<boolean> | null = null;

async function refreshTokens(): Promise<boolean> {
  const refresh_token = tokenStore.getRefresh();
  if (!refresh_token) return false;
  if (!refreshInFlight) {
    refreshInFlight = (async () => {
      try {
        const res = await fetch(`${API_BASE_URL}/api/v1/auth/refresh`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ refresh_token }),
        });
        if (!res.ok) {
          tokenStore.clear();
          return false;
        }
        tokenStore.set((await res.json()) as TokenPair);
        return true;
      } catch {
        return false;
      } finally {
        refreshInFlight = null;
      }
    })();
  }
  return refreshInFlight;
}

export interface RequestOptions extends Omit<RequestInit, "body"> {
  /** JSON-serialisable body, FormData or URLSearchParams. */
  body?: unknown;
  /** Skip the Authorization header (login/register). */
  anonymous?: boolean;
}

export async function apiRequest<T>(path: string, options: RequestOptions = {}, retried = false): Promise<T> {
  const { body, anonymous, headers: extraHeaders, ...init } = options;
  const headers = new Headers(extraHeaders);
  let payload: BodyInit | undefined;

  if (body instanceof FormData || body instanceof URLSearchParams) {
    payload = body;
  } else if (body !== undefined) {
    headers.set("Content-Type", "application/json");
    payload = JSON.stringify(body);
  }

  const token = anonymous ? null : tokenStore.getAccess();
  if (token) headers.set("Authorization", `Bearer ${token}`);

  const response = await fetch(`${API_BASE_URL}${path}`, { ...init, headers, body: payload, cache: "no-store" });

  if (response.status === 401 && !anonymous && !retried && (await refreshTokens())) {
    return apiRequest<T>(path, options, true);
  }
  if (!response.ok) throw await toApiError(response);
  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}

/** Human-readable message for any thrown value. */
export function errorMessage(error: unknown, fallback = "Something went wrong."): string {
  if (error instanceof Error && error.message) return error.message;
  return fallback;
}

/** Download an authenticated binary response (PDF/DOCX/Markdown export) as a file. */
export async function apiDownload(path: string, filename: string, retried = false): Promise<void> {
  const headers = new Headers();
  const token = tokenStore.getAccess();
  if (token) headers.set("Authorization", `Bearer ${token}`);
  const response = await fetch(`${API_BASE_URL}${path}`, { headers, cache: "no-store" });
  if (response.status === 401 && !retried && (await refreshTokens())) return apiDownload(path, filename, true);
  if (!response.ok) throw await toApiError(response);
  const blob = await response.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}
