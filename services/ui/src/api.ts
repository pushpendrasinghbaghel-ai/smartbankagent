export interface Pending {
  validation_id: string;
  amount: string;
  currency: string;
  beneficiary_name: string;
  from_account: string;
  risk: "low" | "medium" | "high";
  risk_reasons: string[];
}

export interface ChatResponse {
  session_id: string;
  reply: string;
  route: string;
  reason: string;
  blocked: boolean;
  trace_id: string;
  span_id: string;
  status: "completed" | "awaiting_confirmation";
  pending: Pending | null;
}

async function post<T>(path: string, body: unknown): Promise<T> {
  const r = await fetch(`/api${path}`, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) });
  if (!r.ok) throw new Error(`${r.status} ${await r.text()}`);
  return r.json();
}

export const chat = (message: string, session_id: string, customer_id: string) =>
  post<ChatResponse>("/chat", { message, session_id, customer_id });
export const confirm = (session_id: string, approve: boolean, customer_id: string) =>
  post<ChatResponse>("/chat/confirm", { session_id, approve, customer_id });
export const feedback = (session_id: string, trace_id: string, span_id: string, label: "up" | "down") =>
  post<{ ok: boolean }>("/feedback", { session_id, trace_id, span_id, label });

// --- admin / demo controls ---
export interface Scenario {
  id: string;
  title: string;
  description: string;
  try: string;
  arize: string;
  dynatrace: string;
}
export interface FaultState {
  scenario: string | null;
  agent: Record<string, unknown>;
  core: Record<string, unknown>;
  fraud: Record<string, unknown>;
}

async function get<T>(path: string): Promise<T> {
  const r = await fetch(`/api${path}`);
  if (!r.ok) throw new Error(`${r.status} ${await r.text()}`);
  return r.json();
}

export const getFaults = () => get<FaultState>("/admin/faults");
export const getScenarios = () => get<{ active: string | null; scenarios: Scenario[] }>("/admin/scenarios");
export const activateScenario = (id: string) => post<FaultState>(`/admin/scenarios/${id}/activate`, {});
export const clearFaults = () => post<FaultState>("/admin/faults/clear", {});
export const resetDemo = () => post<{ status: string }>("/admin/reset-demo", {});
