// 和旧后台同一套接口：GET /admin/api/<path> 读，POST JSON 写；登录用同一个 cookie（路径 /admin）。

export class AuthError extends Error {}

export async function api<T = unknown>(path: string, body?: unknown): Promise<T> {
  const init: RequestInit =
    body === undefined
      ? { cache: "no-store" }
      : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }
  const res = await fetch(`/admin/api/${path}`, init)
  if (res.status === 401) throw new AuthError("未登录")
  let data: (T & { ok?: boolean; error?: string }) | null = null
  try {
    data = await res.json()
  } catch {
    /* 不是 JSON：按状态码报错 */
  }
  if (!res.ok || data?.ok === false) throw new Error(data?.error || `请求失败（${res.status}）`)
  return data as T
}

// ---- 接口返回的数据（只列新后台用到的字段） ----

export interface Brand {
  name: string
  icon: { kind: string; value: string }
}

export interface AdminState {
  needs_setup: boolean
  logged_in: boolean
  session_expires: number | null
  brand: Brand
  online: number
  host: string
}

export interface Attention {
  level: "warn" | "bad"
  text: string
  sub?: string
  page?: string
  action?: string
}

export interface StatusData {
  addresses: { ip: string; ota: string; admin: string }
  checks: { name: string; level: "ok" | "warn" | "error"; detail: string }[]
  stages: { id: string; title: string; value: string }[]
  uptime: number
  hours: number[]
  hours_since: number
  turns_today: number
  cost: { today: Record<string, number>; month: Record<string, number>; currencies: Record<string, string> }
  health: {
    since: number
    rows: Record<"asr" | "llm" | "tts" | "ext", [number, number][]>
    latency: { hours: (number | null)[]; today: number | null; yesterday: number | null; n: number }
    online: number[]
    events: { t: number; kind: string; text: string; device: string }[]
  }
  spend_hours: number[]
  device_turns: Record<string, number>
  latest_client: string
  attention: Attention[]
}

export interface SeenDevice {
  device_id: string
  state: "talking" | "idle" | "offline"
  last_seen: number
  version: string
  name: string
  trouble: string
}

export interface DevicesData {
  now: number
  seen: SeenDevice[]
}

export interface HealthReport {
  at?: number
  cpu?: number
  mem?: number
  temp?: number
  disk?: { used?: number; total?: number } | number
  wifi?: { ssid?: string; signal?: number } | null
  client_uptime?: number
  uptime?: number
  errors?: { t: number; level: string; text: string }[]
  screenshot_at?: number | null
  screenshot_error?: { at: number; text: string }
  pending?: boolean
}

export interface DeviceHealthData {
  activity?: { start: number; seen: Record<string, number[]> }
  devices?: ({ device_id: string } & HealthReport)[]
}
