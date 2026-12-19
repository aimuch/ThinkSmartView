// 时间、数字的中文写法，和旧后台一致。

export function uptimeText(sec: number) {
  const d = Math.floor(sec / 86400), h = Math.floor((sec % 86400) / 3600), m = Math.floor((sec % 3600) / 60)
  return d ? `${d} 天 ${h} 小时` : h ? `${h} 小时 ${m} 分` : `${m} 分钟`
}

export function ago(now: number, ts: number) {
  const s = Math.max(0, Math.round(now - ts))
  if (s < 60) return `${s} 秒前`
  if (s < 3600) return `${Math.floor(s / 60)} 分钟前`
  if (s < 86400) return `${Math.floor(s / 3600)} 小时前`
  return `${Math.floor(s / 86400)} 天前`
}

export function clock(ts: number) {
  const d = new Date(ts * 1000), n = new Date()
  const hm = d.toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit" })
  return d.toDateString() === n.toDateString() ? hm : `${d.getMonth() + 1}/${d.getDate()} ${hm}`
}

export function hourLabel(since: number, i: number) {
  return `${String(new Date((since + i * 3600) * 1000).getHours()).padStart(2, "0")}:00`
}

export const seconds = (ms: number | null | undefined) => (ms == null ? "—" : `${(ms / 1000).toFixed(1)} 秒`)

/** a 比 b 旧（版本号逐段比较） */
export function versionLess(a: string, b: string) {
  const p = (v: string) => String(v || "").split(".").map((x) => parseInt(x, 10) || 0)
  const x = p(a), y = p(b)
  for (let i = 0; i < Math.max(x.length, y.length); i++) {
    if ((x[i] || 0) !== (y[i] || 0)) return (x[i] || 0) < (y[i] || 0)
  }
  return false
}

export async function copyText(text: string) {
  try {
    await navigator.clipboard.writeText(text)
    return true
  } catch {
    // 后台常用 http 打开，clipboard 不可用：退回老办法
    const t = Object.assign(document.createElement("textarea"), { value: text })
    document.body.appendChild(t)
    t.select()
    const ok = document.execCommand("copy")
    t.remove()
    return ok
  }
}
