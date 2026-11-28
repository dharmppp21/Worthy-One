import type {
  AITriageResponse, AutoDependencyGraph, DiscoveredService, Incident, IncidentTimelineEntry,
  RemediationProposal, RootCauseResponse, Runbook, SearchResponse, ServiceGraphResponse, ServiceHealth,
} from "./types";

// In the production build the app is served by nginx, which proxies `/api` to
// the backend (same-origin, no CORS). In Vite dev we call the backend directly.
export const API_BASE_URL = import.meta.env.PROD ? "/api" : "http://127.0.0.1:8000";
// Built in at image build time (VITE_SIGNALFORGE_API_KEY, set by the VM deploy).
// `||` rather than `??`: an unset Docker build arg arrives as "". Local dev
// falls back to the backend's development demo key.
export const API_KEY = import.meta.env.VITE_SIGNALFORGE_API_KEY || "sf-api-key-demo";

class ApiError extends Error {
  constructor(
    public endpoint: string,
    public status: number,
    message: string
  ) {
    super(message);
    this.name = "ApiError";
  }

  userMessage(): string {
    if (this.status === 0) {
      return `Cannot reach the backend. Is the server running at ${API_BASE_URL}?`;
    }
    if (this.status >= 500) {
      return `Server error on ${this.endpoint}. Try again in a moment.`;
    }
    if (this.status === 404) {
      return `Not found: ${this.endpoint}.`;
    }
    if (this.status === 422) {
      return `Invalid request to ${this.endpoint}. Check your input.`;
    }
    if (this.status === 401) {
      return `Authentication failed. Check your API key.`;
    }
    return `Request to ${this.endpoint} failed (${this.status}).`;
  }
}

async function apiFetch<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`${API_BASE_URL}${path}`, {
      ...init,
      headers: {
        "X-API-Key": API_KEY,
        ...init?.headers,
      },
    });
  } catch (err) {
    throw new ApiError(path, 0, String(err));
  }
  if (!response.ok) {
    throw new ApiError(path, response.status, response.statusText);
  }
  return (await response.json()) as T;
}

export async function fetchAITriage(incidentId: string): Promise<AITriageResponse> {
  return apiFetch<AITriageResponse>(`/incidents/${encodeURIComponent(incidentId)}/ai-triage`);
}

export async function fetchRootCause(serviceName: string): Promise<RootCauseResponse> {
  return apiFetch<RootCauseResponse>(`/services/${encodeURIComponent(serviceName)}/root-cause`);
}

export async function fetchRemediation(incidentId: string): Promise<RemediationProposal> {
  return apiFetch<RemediationProposal>(`/incidents/${encodeURIComponent(incidentId)}/remediation`);
}

export async function decideRemediation(
  incidentId: string,
  approved: boolean,
  actor: string = "dashboard-operator",
  note?: string
): Promise<Incident> {
  return apiFetch<Incident>(`/incidents/${encodeURIComponent(incidentId)}/remediation/decision`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ approved, actor, note }),
  });
}

export async function searchKnowledgeBase(query: string, semantic: boolean = false): Promise<SearchResponse> {
  const params = new URLSearchParams({ q: query });
  if (semantic) {
    params.append("semantic", "true");
  }
  return apiFetch<SearchResponse>(`/search?${params.toString()}`);
}

export async function fetchIncidents(): Promise<Incident[]> {
  const data = await apiFetch<{ count: number; incidents: Incident[] }>("/incidents");
  return data.incidents;
}

export async function fetchIncidentDetail(incidentId: string): Promise<Incident> {
  return apiFetch<Incident>(`/incidents/${encodeURIComponent(incidentId)}`);
}

export async function updateIncidentStatus(
  incidentId: string,
  status: "investigating" | "mitigated" | "resolved",
  actor: string = "operator",
  note?: string
): Promise<Incident> {
  return apiFetch<Incident>(`/incidents/${encodeURIComponent(incidentId)}/status`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ status, actor, note }),
  });
}

// The application call graph built from trace events (checkout -> payment...).
// It used to fetch /graph/auto, the same discovered containers the Topology
// and Discovery tabs already show, so none of the three showed the services
// that actually have incidents.
export async function fetchServiceGraph(): Promise<ServiceGraphResponse> {
  return apiFetch<ServiceGraphResponse>("/graph");
}

export async function fetchRunbooks(serviceName?: string): Promise<Runbook[]> {
  const params = serviceName ? `?service_name=${encodeURIComponent(serviceName)}` : "";
  return apiFetch<Runbook[]>(`/runbooks${params}`);
}

export async function createRunbook(data: {
  tenant_id: string;
  service_name: string;
  title: string;
  description: string;
  steps: string[];
}): Promise<Runbook> {
  return apiFetch<Runbook>("/runbooks", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(data),
  });
}

export async function deleteRunbook(runbookId: string): Promise<void> {
  return apiFetch<void>(`/runbooks/${encodeURIComponent(runbookId)}`, {
    method: "DELETE",
  });
}

/* ─── Topology / Discovery API ─── */

export async function fetchDiscoveredServices(): Promise<DiscoveredService[]> {
  return apiFetch<DiscoveredService[]>("/services/discovered");
}

export async function fetchAutoGraph(): Promise<AutoDependencyGraph> {
  return apiFetch<AutoDependencyGraph>("/graph/dependencies");
}

export async function fetchServicesHealth(): Promise<ServiceHealth[]> {
  return apiFetch<ServiceHealth[]>("/services/health");
}

export async function fetchIncidentsByService(serviceName: string): Promise<Incident[]> {
  const data = await apiFetch<{ count: number; incidents: Incident[] }>(
    `/incidents?service_name=${encodeURIComponent(serviceName)}`
  );
  return data.incidents;
}

export { ApiError };
