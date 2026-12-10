const TOKEN = "studio_token";

export function getToken() { return localStorage.getItem(TOKEN); }
export function setToken(t: string | null) { t ? localStorage.setItem(TOKEN, t) : localStorage.removeItem(TOKEN); }

export class ApiError extends Error { status: number; constructor(s: number, m: string) { super(m); this.status = s; } }

export async function api<T = any>(path: string, opts: { method?: string; body?: any; form?: FormData } = {}): Promise<T> {
  const headers: Record<string, string> = {};
  const t = getToken();
  if (t) headers.Authorization = `Bearer ${t}`;
  let body: any;
  if (opts.form) body = opts.form;
  else if (opts.body !== undefined) { headers["Content-Type"] = "application/json"; body = JSON.stringify(opts.body); }
  const r = await fetch(path, { method: opts.method || (body ? "POST" : "GET"), headers, body });
  if (r.status === 401 && !path.startsWith("/api/auth/login")) { setToken(null); location.href = "/login"; }
  const text = await r.text();
  const data = text ? JSON.parse(text) : null;
  if (!r.ok) throw new ApiError(r.status, (data && (data.detail?.toString?.() || JSON.stringify(data.detail))) || r.statusText);
  return data as T;
}

export const post = (p: string, body: any = {}) => api(p, { method: "POST", body });
export const put = (p: string, body: any = {}) => api(p, { method: "PUT", body });
export const patch = (p: string, body: any = {}) => api(p, { method: "PATCH", body });
export const del = (p: string) => api(p, { method: "DELETE" });
