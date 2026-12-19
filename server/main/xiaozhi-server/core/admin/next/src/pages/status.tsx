// 状态页：先回答「有没有事要我管」（横幅、要处理），再看四个数字和小折线、设备、最近 24 小时、最近发生的。
// 内容和旧后台状态页一样（static/ui/status.js），版式用 shadcn/ui + shadcnblocks dashboard3 的指标卡。
import {
  AlertTriangle, ArrowRight, CheckCircle2, ChevronDown, Copy, History, Link2, MonitorSmartphone, RefreshCw, ShieldCheck, Wrench,
} from "lucide-react"
import { useState } from "react"
import { toast } from "sonner"
import { PageHeader } from "@/components/page-header"
import { SparkCard } from "@/components/spark-card"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardAction, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible"
import { Skeleton } from "@/components/ui/skeleton"
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip"
import type { Attention, SeenDevice, StatusData } from "@/lib/api"
import { ago, clock, copyText, hourLabel, seconds, uptimeText, versionLess } from "@/lib/format"
import { legacyUrl } from "@/lib/pages"
import { useDevices, useStatus } from "@/lib/queries"
import { cn } from "@/lib/utils"

const ROWS = [
  ["asr", "语音识别"],
  ["llm", "大模型"],
  ["tts", "语音合成"],
  ["ext", "外部服务"],
] as const

export function StatusPage({ brand }: { brand: string }) {
  const status = useStatus()
  const devices = useDevices()
  const s = status.data
  if (status.isError && !s) return <p className="text-sm text-destructive">读不到状态：{String(status.error.message)}</p>
  if (!s) return <StatusSkeleton />

  const seen = devices.data?.seen || []
  const live = seen.filter((d) => d.state !== "offline")
  const att: Attention[] = [
    ...(s.attention || []),
    ...s.checks.filter((c) => c.level !== "ok").map((c) => ({ level: c.level === "error" ? ("bad" as const) : ("warn" as const), text: c.name, sub: c.detail })),
  ]
  const okChecks = s.checks.filter((c) => c.level === "ok").length
  const cur = Object.keys(s.cost.today || {})[0] || "CNY"
  const sym = s.cost.currencies?.[cur] || "¥"
  const today = s.cost.today?.[cur] || 0
  const month = s.cost.month?.[cur] || 0
  const since = s.health.since || s.hours_since
  const lat = s.health.latency
  const hl = (i: number) => hourLabel(since, i)

  return (
    <div className="flex flex-col gap-5">
      <PageHeader
        title="状态"
        sub={`${brand} · ${s.addresses.ip} · 已运行 ${uptimeText(s.uptime || 0)}`}
        actions={
          <>
            <Button variant="outline" size="sm" asChild>
              <a href={legacyUrl("replay")}>
                <History />
                运行回看
              </a>
            </Button>
            <Button variant="outline" size="sm" onClick={async () => toast(await copyText(s.addresses.ota) ? "已复制 OTA 地址" : "没复制上，手动选一下")}>
              <Copy />
              复制 OTA 地址
            </Button>
            <Button
              variant="outline"
              size="icon-sm"
              aria-label="刷新"
              onClick={() => { status.refetch(); devices.refetch() }}
            >
              <RefreshCw className={cn(status.isFetching && "animate-spin")} />
            </Button>
          </>
        }
      />

      <Banner att={att} live={live.length} total={seen.length} okChecks={okChecks} checks={s.checks.length} turns={s.turns_today} />

      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <SparkCard
          title="在线设备"
          value={<>{live.length}<span className="text-base font-normal text-muted-foreground"> / {seen.length}</span></>}
          note={live.some((d) => d.state === "talking") ? "有设备在对话" : live.length ? "待机中" : seen.length ? "都不在线" : "设备开机后 10 秒内出现"}
          data={s.health.online || []}
          color="var(--chart-2)"
          format={(v) => `${v} 台`}
          hourLabel={hl}
        />
        <SparkCard
          title="今天说了"
          value={<>{s.turns_today || 0}<span className="text-base font-normal text-muted-foreground"> 句</span></>}
          note="所有设备、所有模型"
          data={s.hours || []}
          color="var(--chart-1)"
          format={(v) => `${v} 句`}
          hourLabel={hl}
        />
        <SparkCard
          title="说完到开始回话"
          value={seconds(lat.today)}
          note={lat.n ? `今天 ${lat.n} 句的中位数${lat.yesterday ? ` · 昨天 ${seconds(lat.yesterday)}` : ""}` : "今天还没有记录"}
          data={lat.hours || []}
          color="var(--chart-3)"
          format={(v) => seconds(v)}
          hourLabel={hl}
        />
        <SparkCard
          title="今天的费用"
          value={`${sym}${today.toFixed(2)}`}
          note={`本月 ${sym}${month.toFixed(2)}`}
          data={s.spend_hours || []}
          color="var(--chart-4)"
          format={(v) => `${sym}${v.toFixed(2)}`}
          hourLabel={hl}
        />
      </div>

      <div className="grid gap-4 lg:grid-cols-[minmax(0,1.35fr)_minmax(0,1fr)]">
        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-2"><MonitorSmartphone className="size-4 text-muted-foreground" />设备</CardTitle>
            <CardDescription>待机时每 10 秒一次心跳</CardDescription>
            <CardAction>
              <Button variant="ghost" size="sm" asChild><a href="#devices">设备详情<ArrowRight /></a></Button>
            </CardAction>
          </CardHeader>
          <CardContent className="flex flex-col divide-y">
            {seen.length ? seen.map((d) => <DeviceRow key={d.device_id} d={d} now={devices.data!.now} latest={s.latest_client} turns={s.device_turns[d.device_id]} />)
              : <p className="py-6 text-center text-sm text-muted-foreground">还没有设备连上来。设备开机、联网后 10 秒内会出现在这里。</p>}
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-2"><Wrench className="size-4 text-muted-foreground" />要处理</CardTitle>
            <CardDescription>处理完就不在这里了</CardDescription>
          </CardHeader>
          <CardContent className="flex flex-col gap-1">
            {att.length ? att.map((a, i) => (
              <div key={i} className="flex items-start gap-3 rounded-lg px-2 py-2 hover:bg-muted/60">
                <span className={cn("mt-1.5 size-2 shrink-0 rounded-full", a.level === "bad" ? "bg-destructive" : "bg-amber-500")} />
                <div className="min-w-0 flex-1">
                  <div className="text-sm font-medium">{a.text}</div>
                  {a.sub && <div className="text-xs break-words text-muted-foreground">{a.sub}</div>}
                </div>
                {a.page && (
                  <Button variant="outline" size="xs" asChild>
                    <a href={a.page === "devices" ? "#devices" : legacyUrl(a.page)}>{a.action || "去看看"}</a>
                  </Button>
                )}
              </div>
            )) : (
              <div className="flex items-center gap-2 py-4 text-sm text-muted-foreground"><CheckCircle2 className="size-4 text-emerald-500" />没有要处理的事。</div>
            )}
            <Checks checks={s.checks} ok={okChecks} />
          </CardContent>
        </Card>
      </div>

      <Card>
        <CardHeader>
          <CardTitle>最近 24 小时</CardTitle>
          <CardDescription>每小时一格：绿色都成功，黄色有失败，红色那一小时失败多，灰色没用到。点一格去看那一小时</CardDescription>
        </CardHeader>
        <CardContent className="flex flex-col gap-3">
          {ROWS.map(([k, label]) => <UptimeRow key={k} label={label} sub={k === "ext" ? "天气 · 电台 · 新闻 · 家里的系统 · 媒体" : s.stages.find((x) => x.id === k)?.value} cells={s.health.rows[k] || []} since={since} />)}
          <div className="flex justify-between pl-0 text-xs text-muted-foreground sm:pl-40"><span>24 小时前</span><span>现在</span></div>
        </CardContent>
      </Card>

      <div className="grid gap-4 lg:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle>最近发生的</CardTitle>
            <CardDescription>留 7 天</CardDescription>
          </CardHeader>
          <CardContent>
            {s.health.events.length ? (
              <ol className="relative flex flex-col gap-3 border-l pl-4">
                {s.health.events.slice(0, 12).map((e, i) => (
                  <li key={i} className="relative text-sm">
                    <span className={cn("absolute top-1.5 -left-[21px] size-2.5 rounded-full border-2 border-background",
                      e.kind === "error" ? "bg-destructive" : e.kind === "offline" ? "bg-amber-500" : e.kind === "ok" || e.kind === "online" ? "bg-emerald-500" : "bg-muted-foreground/50")} />
                    <span className="mr-2 text-xs text-muted-foreground tabular-nums">{clock(e.t)}</span>
                    {e.device && <b className="mr-1 font-medium">{deviceName(seen, e.device)}</b>}
                    {e.text}
                  </li>
                ))}
              </ol>
            ) : <p className="text-sm text-muted-foreground">还没有记录。设备上线下线、更新、服务连不上和恢复都会记在这里。</p>}
          </CardContent>
        </Card>
        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-2"><Link2 className="size-4 text-muted-foreground" />连接地址</CardTitle>
            <CardDescription>设备配网时填 OTA 地址</CardDescription>
          </CardHeader>
          <CardContent className="flex flex-col gap-2">
            {([["OTA", s.addresses.ota], ["后台", s.addresses.admin]] as const).map(([k, v]) => (
              <div key={k} className="flex items-center gap-3 rounded-lg border bg-muted/40 px-3 py-2">
                <span className="w-9 shrink-0 text-xs text-muted-foreground">{k}</span>
                <code className="min-w-0 flex-1 truncate font-mono text-sm">{v}</code>
                <Button variant="ghost" size="icon-xs" aria-label={`复制${k}地址`} onClick={async () => toast(await copyText(v) ? `已复制${k}地址` : "没复制上")}>
                  <Copy />
                </Button>
              </div>
            ))}
          </CardContent>
        </Card>
      </div>
    </div>
  )
}

const deviceName = (seen: SeenDevice[], id: string) => seen.find((d) => d.device_id === id)?.name || id

function Banner({ att, live, total, okChecks, checks, turns }: { att: Attention[]; live: number; total: number; okChecks: number; checks: number; turns: number }) {
  const bad = att.some((a) => a.level === "bad")
  const Icon = att.length ? AlertTriangle : ShieldCheck
  return (
    <div className={cn("flex flex-wrap items-center gap-4 rounded-xl border p-4",
      bad ? "border-destructive/30 bg-destructive/5" : att.length ? "border-amber-500/30 bg-amber-500/5" : "border-emerald-500/30 bg-emerald-500/5")}>
      <span className={cn("flex size-10 items-center justify-center rounded-lg",
        bad ? "bg-destructive/10 text-destructive" : att.length ? "bg-amber-500/10 text-amber-600 dark:text-amber-400" : "bg-emerald-500/10 text-emerald-600 dark:text-emerald-400")}>
        <Icon className="size-5" />
      </span>
      <div className="min-w-0 flex-1">
        <div className="font-semibold">{att.length ? `${att.length} 件事要处理` : "一切正常"}</div>
        <div className="text-sm text-muted-foreground">
          {live} / {total} 台设备在线 · 环境自检 {okChecks}/{checks} 项正常{turns ? ` · 今天说了 ${turns} 句` : ""}
        </div>
      </div>
      {att.length > 0 && (
        <div className="flex flex-wrap gap-1.5">
          {att.slice(0, 4).map((a, i) => (
            <Badge key={i} variant={a.level === "bad" ? "destructive" : "outline"} className={cn(a.level === "warn" && "border-amber-500/40 text-amber-700 dark:text-amber-300")}>
              {a.text.length > 14 ? `${a.text.slice(0, 13)}…` : a.text}
            </Badge>
          ))}
        </div>
      )}
    </div>
  )
}

const STATE: Record<SeenDevice["state"], [string, string]> = {
  talking: ["对话中", "bg-primary"],
  idle: ["待机", "bg-emerald-500"],
  offline: ["离线", "bg-muted-foreground/40"],
}

function DeviceRow({ d, now, latest, turns }: { d: SeenDevice; now: number; latest: string; turns?: number }) {
  const [label, dot] = STATE[d.state] || STATE.offline
  const old = latest && d.version && versionLess(d.version, latest)
  return (
    <div className="flex items-center gap-3 py-3 first:pt-0 last:pb-0">
      <span className={cn("size-2.5 shrink-0 rounded-full", dot, d.state === "talking" && "animate-pulse")} />
      <div className="min-w-0 flex-1">
        <div className="truncate text-sm font-medium">{d.name || d.device_id}</div>
        <div className="truncate text-xs text-muted-foreground">
          {label} · {d.state === "offline" ? `${ago(now, d.last_seen)}在线` : ago(now, d.last_seen)}{turns ? ` · 今天 ${turns} 句` : ""}
          {d.trouble && <span className="text-amber-600 dark:text-amber-400"> · {d.trouble}</span>}
        </div>
      </div>
      {d.version && <code className="font-mono text-xs text-muted-foreground">{d.version}</code>}
      {old && <Badge variant="secondary" className="text-[11px]">能更新</Badge>}
    </div>
  )
}

function Checks({ checks, ok }: { checks: StatusData["checks"]; ok: number }) {
  const [open, setOpen] = useState(false)
  return (
    <Collapsible open={open} onOpenChange={setOpen} className="mt-2 border-t pt-2">
      <CollapsibleTrigger className="flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-sm text-muted-foreground hover:bg-muted/60">
        环境自检 {ok}/{checks.length} 项正常
        <ChevronDown className={cn("ml-auto size-4 transition-transform", open && "rotate-180")} />
      </CollapsibleTrigger>
      <CollapsibleContent className="flex flex-col gap-1 px-2 pt-1">
        {checks.map((c) => (
          <div key={c.name} className="flex items-center gap-2 text-sm">
            <span className={cn("size-1.5 shrink-0 rounded-full", c.level === "ok" ? "bg-emerald-500" : c.level === "warn" ? "bg-amber-500" : "bg-destructive")} />
            <span className="shrink-0">{c.name}</span>
            <span className="truncate text-xs text-muted-foreground" title={c.detail}>{c.detail}</span>
          </div>
        ))}
      </CollapsibleContent>
    </Collapsible>
  )
}

function UptimeRow({ label, sub, cells, since }: { label: string; sub?: string; cells: [number, number][]; since: number }) {
  const ok = cells.reduce((a, c) => a + c[0], 0), bad = cells.reduce((a, c) => a + c[1], 0)
  const pctText = ok + bad ? `${Math.floor((ok / (ok + bad)) * 1000) / 10}%` : "—"
  return (
    <div className="flex flex-col gap-1.5 sm:flex-row sm:items-center sm:gap-4">
      <div className="flex w-full items-start gap-2 sm:w-36 sm:shrink-0">
        <div className="min-w-0 flex-1">
          <div className="text-sm font-medium">{label}</div>
          {sub && <div className="truncate text-xs text-muted-foreground" title={sub}>{sub}</div>}
        </div>
        <span className={cn("text-sm tabular-nums sm:hidden", bad ? "text-destructive" : "text-muted-foreground")}>{pctText}</span>
      </div>
      <div className="grid flex-1 grid-cols-24 gap-[3px]">
        {cells.map((c, i) => {
          const tone = c[1] ? (c[1] > c[0] ? "bg-destructive" : "bg-amber-400") : c[0] ? "bg-emerald-500" : "bg-muted"
          const text = `${hourLabel(since, i)}：${c[0] + c[1] ? `成功 ${c[0]} 次${c[1] ? `、失败 ${c[1]} 次` : ""}` : "没用到"}`
          return (
            <Tooltip key={i}>
              <TooltipTrigger asChild>
                <a href={`${legacyUrl("replay")}/${since + i * 3600}`} aria-label={`${label} ${text}`}
                  className={cn("h-7 rounded-[3px] transition-opacity hover:opacity-75", tone)} />
              </TooltipTrigger>
              <TooltipContent>{text}</TooltipContent>
            </Tooltip>
          )
        })}
      </div>
      <span className={cn("hidden w-14 shrink-0 text-right text-sm tabular-nums sm:block", bad ? "text-destructive" : "text-muted-foreground")}>
        {pctText}
      </span>
    </div>
  )
}

function StatusSkeleton() {
  return (
    <div className="flex flex-col gap-5">
      <Skeleton className="h-9 w-48" />
      <Skeleton className="h-[74px] rounded-xl" />
      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">{[0, 1, 2, 3].map((i) => <Skeleton key={i} className="h-[118px] rounded-xl" />)}</div>
      <div className="grid gap-4 lg:grid-cols-2"><Skeleton className="h-64 rounded-xl" /><Skeleton className="h-64 rounded-xl" /></div>
    </div>
  )
}
