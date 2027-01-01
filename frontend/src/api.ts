export type Scope = "auto" | "full";
export type Availability = "available" | "unavailable" | "all";
export type Sort = "number_asc" | "number_desc" | "availability" | "pattern";

export type Criteria = {
  patterns: string[];
  scope: Scope;
  availability: Availability;
  minimum: string | null;
  maximum: string | null;
  sort: Sort;
  limit: number;
};
export type Match = { id: number; number: string; available: boolean };
export type SearchPage = { results: Match[]; next_cursor: string | null; total_results: number | null };
export type Hold = { id: number; number: string; expires_at: string };

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

async function request<T>(path: string, options: RequestInit): Promise<T> {
  const response = await fetch(path, { ...options, cache: "no-store" });
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    const message = typeof body?.detail === "string" ? body.detail : "The request could not be completed.";
    throw new ApiError(response.status, message);
  }
  return response.json() as Promise<T>;
}

export function search(criteria: Criteria, cursor: string | null, signal: AbortSignal) {
  return request<SearchPage>("/search", {
    method: "POST", signal, headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ...criteria, cursor, include_total: true }),
  });
}

export function createSession() {
  return request<{ token: string }>("/sessions", { method: "POST" });
}

export function holdNumber(id: number, token: string, requestKey: string) {
  return request<Hold>(`/numbers/${id}/hold`, {
    method: "POST",
    headers: { Authorization: `Bearer ${token}`, "Idempotency-Key": requestKey },
  });
}
