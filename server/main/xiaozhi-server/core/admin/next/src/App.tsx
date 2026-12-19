import { useQuery, useQueryClient } from "@tanstack/react-query"
import { Loader2 } from "lucide-react"
import { useEffect, useState } from "react"
import { AppSidebar } from "@/components/app-sidebar"
import { CommandMenu } from "@/components/command-menu"
import { LoginView } from "@/components/login-view"
import { SiteHeader } from "@/components/site-header"
import { SidebarInset, SidebarProvider } from "@/components/ui/sidebar"
import { useHashPage } from "@/hooks/use-hash-page"
import { api, type AdminState, AuthError } from "@/lib/api"
import { PAGES } from "@/lib/pages"
import { useDevices } from "@/lib/queries"
import { DevicesPage } from "@/pages/devices"
import { LegacyPage } from "@/pages/legacy"
import { StatusPage } from "@/pages/status"

export default function App() {
  const qc = useQueryClient()
  const state = useQuery({ queryKey: ["state"], queryFn: () => api<AdminState>("state"), staleTime: Infinity })
  // 任何一个接口说「未登录」（会话过期、在别处改了密码）：回到登录页
  useEffect(() => qc.getQueryCache().subscribe((e) => {
    if (e.type === "updated" && e.query.state.error instanceof AuthError && e.query.queryKey[0] !== "state") {
      qc.setQueryData<AdminState>(["state"], (s) => (s ? { ...s, logged_in: false } : s))
    }
  }), [qc])

  if (!state.data) {
    return (
      <div className="flex min-h-svh items-center justify-center text-muted-foreground">
        {state.isError ? `连不上网关：${state.error.message}` : <Loader2 className="animate-spin" />}
      </div>
    )
  }
  if (state.data.needs_setup || !state.data.logged_in) {
    return <LoginView state={state.data} onDone={() => { qc.removeQueries({ predicate: (q) => q.queryKey[0] !== "state" }); state.refetch() }} />
  }
  return <Shell brand={state.data.brand?.name || "小麦网关"} />
}

function Shell({ brand }: { brand: string }) {
  const qc = useQueryClient()
  const [page, go] = useHashPage()
  const [search, setSearch] = useState(false)
  const devices = useDevices()
  const online = devices.isError ? null : (devices.data?.seen || []).filter((d) => d.state !== "offline").length
  useEffect(() => { document.title = `${PAGES[page].title} · ${brand}` }, [page, brand])

  async function logout() {
    await api("logout", {}).catch(() => {})
    qc.clear()
    qc.setQueryData(["state"], undefined)
    qc.invalidateQueries({ queryKey: ["state"] })
  }

  return (
    <SidebarProvider>
      <AppSidebar page={page} brand={brand} online={online} onLogout={logout} />
      <SidebarInset className="min-w-0">
        <SiteHeader page={page} onSearch={() => setSearch(true)} />
        <main className="flex flex-1 flex-col p-4 md:p-6">
          <div className="mx-auto flex w-full max-w-7xl flex-1 flex-col">
            {page === "status" ? <StatusPage brand={brand} /> : page === "devices" ? <DevicesPage /> : <LegacyPage page={page} />}
          </div>
        </main>
      </SidebarInset>
      <CommandMenu open={search} onOpenChange={setSearch} go={go} />
    </SidebarProvider>
  )
}
