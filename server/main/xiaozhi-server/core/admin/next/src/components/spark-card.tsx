// 带小折线的指标卡：来自 shadcnblocks dashboard3 的 StatsCards（卡片右边一条面积小折线，悬停看每小时的值）。
import type { ReactNode } from "react"
import { Area, AreaChart, Tooltip, YAxis } from "recharts"
import { type ChartConfig, ChartContainer } from "@/components/ui/chart"
import { cn } from "@/lib/utils"

interface Props {
  title: string
  value: ReactNode
  note?: ReactNode
  data: (number | null)[]
  color: string
  format?: (v: number) => string
  hourLabel?: (i: number) => string
  className?: string
}

export function SparkCard({ title, value, note, data, color, format = String, hourLabel, className }: Props) {
  const id = `spark-${title}`
  const points = data.map((v, i) => ({ i, v }))
  const config = { v: { label: title, color } } satisfies ChartConfig
  return (
    <div className={cn("flex flex-col gap-3 rounded-xl border bg-card p-4 shadow-xs sm:p-5", className)}>
      <div className="flex items-start justify-between gap-3">
        <div className="flex min-w-0 flex-col gap-1">
          <span className="text-sm text-muted-foreground">{title}</span>
          <span className="text-2xl font-semibold tracking-tight tabular-nums">{value}</span>
        </div>
        <div className="h-12 w-28 shrink-0">
          {data.filter((v) => v != null).length >= 2 && (
            <ChartContainer config={config} className="aspect-auto h-full w-full">
              <AreaChart data={points} margin={{ top: 2, bottom: 0, left: 0, right: 0 }}>
                <defs>
                  <linearGradient id={id} x1="0" y1="0" x2="0" y2="1">
                    <stop offset="0%" stopColor={color} stopOpacity={0.28} />
                    <stop offset="100%" stopColor={color} stopOpacity={0.02} />
                  </linearGradient>
                </defs>
                <YAxis hide domain={[0, "dataMax"]} />
                <Tooltip
                  cursor={{ strokeOpacity: 0.2 }}
                  content={({ active, payload }) => {
                    if (!active || !payload?.length || payload[0].value == null) return null
                    const p = payload[0].payload as { i: number; v: number }
                    return (
                      <div className="rounded-md border bg-popover px-2 py-1 text-xs shadow-lg">
                        {hourLabel && <span className="mr-1.5 text-muted-foreground">{hourLabel(p.i)}</span>}
                        <span className="font-medium">{format(p.v)}</span>
                      </div>
                    )
                  }}
                />
                <Area type="monotone" dataKey="v" stroke={color} strokeWidth={1.6} fill={`url(#${id})`} dot={false} connectNulls={false} isAnimationActive={false} />
              </AreaChart>
            </ChartContainer>
          )}
        </div>
      </div>
      {note && <div className="truncate text-xs text-muted-foreground">{note}</div>}
    </div>
  )
}
