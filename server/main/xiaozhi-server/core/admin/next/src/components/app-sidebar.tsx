// 侧栏：来自 shadcnblocks application-shell2（inset、能收成只剩图标），换成小麦网关的分组和页面。
import { ExternalLink, LogOut, MoreHorizontal, Wheat } from "lucide-react"
import type * as React from "react"
import {
  DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuLabel, DropdownMenuSeparator, DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import { ScrollArea } from "@/components/ui/scroll-area"
import {
  Sidebar, SidebarContent, SidebarFooter, SidebarGroup, SidebarGroupContent, SidebarGroupLabel, SidebarHeader,
  SidebarMenu, SidebarMenuBadge, SidebarMenuButton, SidebarMenuItem, SidebarRail, SidebarTrigger,
} from "@/components/ui/sidebar"
import { GROUPS, legacyUrl } from "@/lib/pages"
import { cn } from "@/lib/utils"

interface Props extends React.ComponentProps<typeof Sidebar> {
  page: string
  brand: string
  online: number | null
  onLogout: () => void
}

export function AppSidebar({ page, brand, online, onLogout, ...props }: Props) {
  return (
    <Sidebar variant="inset" collapsible="icon" {...props}>
      <SidebarHeader>
        <div className="flex items-center gap-2 group-data-[collapsible=icon]:flex-col">
          <SidebarMenu>
            <SidebarMenuItem>
              <SidebarMenuButton size="lg" tooltip={brand} asChild>
                <a href="#status">
                  <div className="flex aspect-square size-8 items-center justify-center rounded-lg bg-gradient-to-br from-sky-400 to-primary text-primary-foreground shadow-sm">
                    <Wheat className="size-4.5" />
                  </div>
                  <div className="flex flex-col gap-0.5 leading-none">
                    <span className="font-semibold">{brand}</span>
                    <span className="text-xs text-muted-foreground">管理后台</span>
                  </div>
                </a>
              </SidebarMenuButton>
            </SidebarMenuItem>
          </SidebarMenu>
          <SidebarTrigger className="ml-auto group-data-[collapsible=icon]:ml-0" />
        </div>
      </SidebarHeader>
      <SidebarContent className="overflow-hidden">
        <ScrollArea className="min-h-0 flex-1">
          {GROUPS.map((group) => (
            <SidebarGroup key={group.title} className="py-1">
              <SidebarGroupLabel>{group.title}</SidebarGroupLabel>
              <SidebarGroupContent>
                <SidebarMenu>
                  {group.pages.map((p) => (
                    <SidebarMenuItem key={p.id}>
                      <SidebarMenuButton asChild isActive={page === p.id} tooltip={p.title}>
                        <a href={`#${p.id}`}>
                          <p.icon className={cn("size-4", p.ai && "text-violet-500 dark:text-violet-400")} />
                          <span>{p.title}</span>
                        </a>
                      </SidebarMenuButton>
                      {!p.ready && (
                        <SidebarMenuBadge className="text-[10px] font-normal text-muted-foreground/70">旧版</SidebarMenuBadge>
                      )}
                    </SidebarMenuItem>
                  ))}
                </SidebarMenu>
              </SidebarGroupContent>
            </SidebarGroup>
          ))}
        </ScrollArea>
      </SidebarContent>
      <SidebarFooter>
        <SidebarMenu>
          <SidebarMenuItem>
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <SidebarMenuButton size="lg" tooltip="设备在线和账号">
                  <span className="relative flex size-8 items-center justify-center rounded-lg border bg-background">
                    <span className={cn("size-2.5 rounded-full", online ? "bg-emerald-500" : "bg-muted-foreground/40")} />
                    {online ? <span className="absolute size-2.5 animate-ping rounded-full bg-emerald-500/50" /> : null}
                  </span>
                  <div className="flex min-w-0 flex-col gap-0.5 leading-none">
                    <span className="truncate text-sm font-medium">
                      {online == null ? "连不上网关" : online ? `${online} 台设备在线` : "没有设备在线"}
                    </span>
                    <span className="text-xs text-muted-foreground">管理员</span>
                  </div>
                  <MoreHorizontal className="ml-auto size-4" />
                </SidebarMenuButton>
              </DropdownMenuTrigger>
              <DropdownMenuContent side="top" align="start" className="w-56">
                <DropdownMenuLabel className="text-xs text-muted-foreground">账号</DropdownMenuLabel>
                <DropdownMenuItem asChild>
                  <a href={legacyUrl(page)}>
                    <ExternalLink />
                    打开旧版后台
                  </a>
                </DropdownMenuItem>
                <DropdownMenuSeparator />
                <DropdownMenuItem variant="destructive" onSelect={onLogout}>
                  <LogOut />
                  退出登录
                </DropdownMenuItem>
              </DropdownMenuContent>
            </DropdownMenu>
          </SidebarMenuItem>
        </SidebarMenu>
      </SidebarFooter>
      <SidebarRail />
    </Sidebar>
  )
}
