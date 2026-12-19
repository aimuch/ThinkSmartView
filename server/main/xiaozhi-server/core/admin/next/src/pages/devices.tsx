// 设备总览：每台一张卡（状态、版本、健康、最近 24 小时、后台看屏幕）。每台的默认模型、音色、人设、插件和重启、关机，
// 这一版还在旧后台的「设备」页（卡片上的「设置」直接过去）。
import { useMutation, useQueryClient } from "@tanstack/react-query"
import { Camera, Cpu, ExternalLink, HardDrive, ImageOff, Loader2, MemoryStick, Search, Thermometer, Wifi } from "lucide-react"
import { useMemo, useState } from "react"
import { toast } from "sonner"
import { PageHeader } from "@/components/page-header"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardFooter, CardHeader } from "@/components/ui/card"
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { Empty, EmptyDescription, EmptyHeader, EmptyMedia, EmptyTitle } from "@/components/ui/empty"
import { Input } from "@/components/ui/input"
import { Progress } from "@/components/ui/progress"
import { Skeleton } from "@/components/ui/skeleton"
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group"
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip"
import { api, type HealthReport, type SeenDevice } from "@/lib/api"
import { ago, hourLabel, uptimeText, versionLess } from "@/lib/format"
import { legacyUrl } from "@/lib/pages"
import { useDeviceHealth, useDevices, useStatus } from "@/lib/queries"
import { cn } from "@/lib/utils"

type Filter = "all" | "online" | "issues"

function issues(d: SeenDevice, h?: HealthReport) {
  const now = Date.now() / 1000
  return d.state === "offline" || !!d.trouble || (h?.temp ?? 0) >= 70 || (h?.mem ?? 0) >= 92 || (h?.cpu ?? 0) >= 85 ||
    !!h?.errors?.some((e) => ["error", "critical"].includes(e.level) && now - e.t < 3600)
}

export function DevicesPage() {
  const devices = useDevices()
  const health = useDeviceHealth()
  const status = useStatus()
  const [filter, setFilter] = useState<Filter>("all")
  const [q, setQ] = useState("")
  const [shot, setShot] = useState<SeenDevice | null>(null)

  const healthBy = useMemo(() => new Map((health.data?.devices || []).map((h) => [h.device_id, h])), [health.data])
  const all = devices.data?.seen || []
  const shown = all.filter((d) => {
    const h = healthBy.get(d.device_id)
    if (filter === "online" && d.state === "offline") return false
    if (filter === "issues" && !issues(d, h)) return false
    const term = q.trim().toLowerCase()
    return !term || `${d.name} ${d.device_id} ${d.version}`.toLowerCase().includes(term)
  })
  const counts = { all: all.length, online: all.filter((d) => d.state !== "offline").length, issues: all.filter((d) => issues(d, healthBy.get(d.device_id))).length }

  return (
    <div className="flex flex-col gap-5">
      <PageHeader
        title="设备"
        sub="每台设备的在线状态、健康和屏幕；默认模型、音色、人设和重启在旧版设备页"
        actions={
          <Button variant="outline" size="sm" asChild>
            <a href={legacyUrl("devices")}><ExternalLink />设备设置（旧版）</a>
          </Button>
        }
      />
      <div className="flex flex-wrap items-center gap-3">
        <ToggleGroup type="single" variant="outline" size="sm" value={filter} onValueChange={(v) => v && setFilter(v as Filter)}>
          <ToggleGroupItem value="all">全部 {counts.all}</ToggleGroupItem>
          <ToggleGroupItem value="online">在线 {counts.online}</ToggleGroupItem>
          <ToggleGroupItem value="issues" className={cn(counts.issues && "text-amber-700 dark:text-amber-300")}>有问题 {counts.issues}</ToggleGroupItem>
        </ToggleGroup>
        <div className="relative ml-auto w-full sm:w-64">
          <Search className="pointer-events-none absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-muted-foreground" />
          <Input value={q} onChange={(e) => setQ(e.target.value)} placeholder="按名字、编号或版本找" className="pl-8" />
        </div>
      </div>

      {!devices.data ? (
        <div className="grid gap-4 md:grid-cols-2 2xl:grid-cols-3">{[0, 1].map((i) => <Skeleton key={i} className="h-80 rounded-xl" />)}</div>
      ) : shown.length ? (
        <div className="grid gap-4 md:grid-cols-2 2xl:grid-cols-3">
          {shown.map((d) => (
            <DeviceCard key={d.device_id} d={d} h={healthBy.get(d.device_id)} now={devices.data!.now} latest={status.data?.latest_client || ""}
              activity={health.data?.activity} onShot={() => setShot(d)} />
          ))}
        </div>
      ) : (
        <Empty className="border">
          <EmptyHeader>
            <EmptyTitle>{all.length ? "没有符合条件的设备" : "还没有设备连上来"}</EmptyTitle>
            <EmptyDescription>{all.length ? "换个筛选或搜索词试试。" : "设备开机、联网后 10 秒内会出现在这里。"}</EmptyDescription>
          </EmptyHeader>
        </Empty>
      )}
      <ScreenshotDialog device={shot} h={shot ? healthBy.get(shot.device_id) : undefined} onClose={() => setShot(null)} />
    </div>
  )
}

const STATE: Record<SeenDevice["state"], [string, string]> = {
  talking: ["对话中", "bg-primary"],
  idle: ["在线", "bg-emerald-500"],
  offline: ["离线", "bg-muted-foreground/40"],
}

const pct = (used?: number, total?: number) => (used != null && total ? Math.round((used / total) * 100) : undefined)

function Meter({ icon: Icon, label, value, unit = "%", warn, max = 100 }: { icon: typeof Cpu; label: string; value?: number; unit?: string; warn: number; max?: number }) {
  const v = value == null ? undefined : Math.round(value)
  return (
    <div className="flex flex-col gap-1.5">
      <div className="flex items-center gap-1.5 text-xs text-muted-foreground">
        <Icon className="size-3.5" />
        {label}
        <span className={cn("ml-auto font-medium tabular-nums text-foreground", v != null && v >= warn && "text-amber-600 dark:text-amber-400")}>
          {v == null ? "—" : `${v}${unit}`}
        </span>
      </div>
      <Progress value={v == null ? 0 : Math.min(100, (v / max) * 100)} className={cn("h-1.5", v != null && v >= warn && "[&>[data-slot=progress-indicator]]:bg-amber-500")} />
    </div>
  )
}

function DeviceCard({ d, h, now, latest, activity, onShot }: {
  d: SeenDevice; h?: HealthReport; now: number; latest: string; activity?: { start: number; seen: Record<string, number[]> }; onShot: () => void
}) {
  const [label, dot] = STATE[d.state] || STATE.offline
  const old = latest && d.version && versionLess(d.version, latest)
  const disk = typeof h?.disk === "object" ? pct(h.disk.used, h.disk.total) : h?.disk
  const wifi = h?.wifi?.ssid ? `${h.wifi.ssid}${h.wifi.signal != null ? ` · ${h.wifi.signal} dBm` : ""}` : ""
  const fresh = h?.at && now - h.at < 300
  const recentErr = h?.errors?.filter((e) => now - e.t < 3600) || []
  const hours = activity?.seen[d.device_id] || []
  return (
    <Card className={cn("gap-4", issues(d, h) && "border-amber-500/40")}>
      <CardHeader className="flex flex-row items-start gap-3">
        <span className={cn("mt-1.5 size-2.5 shrink-0 rounded-full", dot, d.state === "talking" && "animate-pulse")} />
        <div className="min-w-0 flex-1">
          <div className="truncate font-semibold">{d.name || d.device_id}</div>
          <div className="truncate text-xs text-muted-foreground">
            {label} · {d.state === "offline" ? `${ago(now, d.last_seen)}在线` : `心跳 ${ago(now, d.last_seen)}`}
            {d.name && <span className="font-mono"> · {d.device_id}</span>}
          </div>
        </div>
        <div className="flex shrink-0 items-center gap-1.5">
          {d.version && <Badge variant="outline" className="font-mono text-[11px]">{d.version}</Badge>}
          {old && <Badge variant="secondary" className="text-[11px]">能更新</Badge>}
        </div>
      </CardHeader>
      <CardContent className="flex flex-col gap-4">
        {d.trouble && <p className="rounded-lg bg-amber-500/10 px-3 py-2 text-sm text-amber-800 dark:text-amber-200">{d.trouble}</p>}
        <div className={cn("grid grid-cols-2 gap-x-5 gap-y-3", !fresh && "opacity-60")}>
          <Meter icon={Cpu} label="CPU" value={h?.cpu} warn={85} />
          <Meter icon={MemoryStick} label="内存" value={h?.mem} warn={92} />
          <Meter icon={Thermometer} label="温度" value={h?.temp} unit="°C" warn={70} max={90} />
          <Meter icon={HardDrive} label="存储" value={disk} warn={90} />
        </div>
        <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted-foreground">
          {wifi && <span className="flex items-center gap-1"><Wifi className="size-3.5" />{wifi}</span>}
          {h?.client_uptime != null && <span>客户端已运行 {uptimeText(h.client_uptime)}</span>}
          {h?.at ? <span>{fresh ? "健康数据" : "健康数据停在"} {ago(now, h.at)}</span> : <span>还没有健康数据（客户端每分钟报一次）</span>}
        </div>
        {recentErr.length > 0 && (
          <div className="rounded-lg border border-destructive/20 bg-destructive/5 px-3 py-2 text-xs">
            <div className="mb-1 font-medium text-destructive">最近一小时 {recentErr.length} 条错误</div>
            <div className="truncate text-muted-foreground" title={recentErr[0].text}>{recentErr[0].text}</div>
          </div>
        )}
        {activity && (
          <div className="flex flex-col gap-1.5">
            <div className="text-xs text-muted-foreground">最近 24 小时</div>
            <div className="grid grid-cols-24 gap-[3px]">
              {Array.from({ length: 24 }, (_, i) => {
                const on = hours.includes(i)
                return (
                  <Tooltip key={i}>
                    <TooltipTrigger asChild>
                      <a href={`${legacyUrl("replay")}/${activity.start + i * 3600}`} aria-label={`${hourLabel(activity.start, i)} ${on ? "有活动" : "无记录"}`}
                        className={cn("h-4 rounded-[3px] hover:opacity-75", on ? "bg-primary/70" : "bg-muted")} />
                    </TooltipTrigger>
                    <TooltipContent>{hourLabel(activity.start, i)} {on ? "有活动" : "无记录"}</TooltipContent>
                  </Tooltip>
                )
              })}
            </div>
          </div>
        )}
      </CardContent>
      <CardFooter className="mt-auto gap-2 border-t">
        <Button variant="outline" size="sm" onClick={onShot} disabled={d.state === "offline" && !h?.screenshot_at}>
          <Camera />
          看屏幕
        </Button>
        <Button variant="ghost" size="sm" className="ml-auto" asChild>
          <a href={`${legacyUrl("devices")}`}>设置<ExternalLink /></a>
        </Button>
      </CardFooter>
    </Card>
  )
}

function ScreenshotDialog({ device, h, onClose }: { device: SeenDevice | null; h?: HealthReport; onClose: () => void }) {
  const qc = useQueryClient()
  const ask = useMutation({
    mutationFn: (id: string) => api("device-health/screenshot", { device: id }),
    onSuccess: () => {
      toast("已请设备截一张，十几秒内回来")
      // 设备下次来报到时截图上传：这几秒内多查几次
      ;[4, 9, 15, 25].forEach((s) => setTimeout(() => qc.invalidateQueries({ queryKey: ["device-health"] }), s * 1000))
    },
    onError: (e) => toast.error(e.message),
  })
  const at = h?.screenshot_at
  return (
    <Dialog open={!!device} onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="sm:max-w-3xl">
        <DialogHeader>
          <DialogTitle>{device ? device.name || device.device_id : ""} 的屏幕</DialogTitle>
          <DialogDescription>
            {at ? `截于 ${new Date(at * 1000).toLocaleString("zh-CN")}` : "还没有截过"}
            {h?.screenshot_error && ` · 上次没截成：${h.screenshot_error.text}`}
          </DialogDescription>
        </DialogHeader>
        <div className="flex min-h-64 items-center justify-center overflow-hidden rounded-lg border bg-muted/40">
          {at && device ? (
            <img src={`/admin/api/device-health/screenshot/${encodeURIComponent(device.device_id)}?t=${at}`} alt="设备屏幕" className="max-h-[65vh] w-auto object-contain" />
          ) : (
            <Empty>
              <EmptyHeader>
                <EmptyMedia variant="icon"><ImageOff /></EmptyMedia>
                <EmptyDescription>点下面的按钮，让设备截一张现在的屏幕</EmptyDescription>
              </EmptyHeader>
            </Empty>
          )}
        </div>
        <div className="flex justify-end">
          <Button onClick={() => device && ask.mutate(device.device_id)} disabled={!device || ask.isPending || h?.pending || device.state === "offline"}>
            {(ask.isPending || h?.pending) ? <Loader2 className="animate-spin" /> : <Camera />}
            {h?.pending ? "等设备截图…" : at ? "再截一张" : "截一张"}
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  )
}
