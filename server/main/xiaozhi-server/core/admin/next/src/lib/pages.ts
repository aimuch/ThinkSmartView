// 后台的页面：分组、图标和旧后台一样（地址也一样：#status、#devices……）。
// ready：已经搬到新后台的页面；其余的在新后台里一键跳到旧后台的同一页（/admin#页面），旧后台一直留着。
import {
  Activity, AtSign, AudioLines, Bot, Brain, Cloud, DatabaseBackup, History, Images, type LucideIcon, Mic,
  MonitorSmartphone, Music4, RefreshCw, Route, Sparkles, Wallet, Workflow, GraduationCap, Zap,
} from "lucide-react"

export interface PageInfo {
  id: string
  title: string
  icon: LucideIcon
  ready?: boolean
  ai?: boolean
  hint?: string
}

export const GROUPS: { title: string; pages: PageInfo[] }[] = [
  {
    title: "概览",
    pages: [
      { id: "status", title: "状态", icon: Activity, ready: true, hint: "要处理的事、在线设备、最近 24 小时" },
      { id: "replay", title: "运行回看", icon: History, hint: "按小时回看设备、服务和对话" },
      { id: "devices", title: "设备", icon: MonitorSmartphone, ready: true, hint: "每台设备的状态、健康和截屏" },
      { id: "how", title: "工作原理", icon: Workflow, hint: "一句话从收音到回答经过哪些环节" },
    ],
  },
  {
    title: "家人",
    pages: [
      { id: "kids", title: "孩子和学习", icon: GraduationCap },
      { id: "album", title: "家庭相册", icon: Images },
    ],
  },
  {
    title: "模型",
    pages: [
      { id: "llm", title: "大模型", icon: Sparkles, ai: true },
      { id: "calls", title: "称呼", icon: AtSign, ai: true },
      { id: "agents", title: "智能体", icon: Bot, ai: true },
      { id: "memory", title: "记忆", icon: Brain },
      { id: "cost", title: "费用", icon: Wallet },
    ],
  },
  {
    title: "语音",
    pages: [
      { id: "asr", title: "语音识别", icon: Mic },
      { id: "tts", title: "语音合成", icon: AudioLines },
      { id: "commands", title: "口令", icon: Zap },
    ],
  },
  {
    title: "服务",
    pages: [
      { id: "services", title: "外部服务", icon: Cloud },
      { id: "media", title: "媒体", icon: Music4 },
      { id: "intent", title: "意图识别", icon: Route },
    ],
  },
  {
    title: "系统",
    pages: [
      { id: "update", title: "更新网关", icon: RefreshCw },
      { id: "backup", title: "备份", icon: DatabaseBackup },
    ],
  },
]

export const PAGES: Record<string, PageInfo & { group: string }> = Object.fromEntries(
  GROUPS.flatMap((g) => g.pages.map((p) => [p.id, { ...p, group: g.title }])),
)

export const legacyUrl = (id: string) => `/admin#${id}`
