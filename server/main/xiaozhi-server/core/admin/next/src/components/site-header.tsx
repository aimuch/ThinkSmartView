import { ExternalLink, Monitor, Moon, Search, Sun } from "lucide-react"
import { useTheme } from "next-themes"
import { Breadcrumb, BreadcrumbItem, BreadcrumbList, BreadcrumbPage, BreadcrumbSeparator } from "@/components/ui/breadcrumb"
import { Button } from "@/components/ui/button"
import { Kbd } from "@/components/ui/kbd"
import { Separator } from "@/components/ui/separator"
import { SidebarTrigger } from "@/components/ui/sidebar"
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group"
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip"
import { legacyUrl, PAGES } from "@/lib/pages"

export function SiteHeader({ page, onSearch }: { page: string; onSearch: () => void }) {
  const info = PAGES[page]
  const { theme, setTheme } = useTheme()
  return (
    <header className="sticky top-0 z-10 flex h-14 shrink-0 items-center gap-2 rounded-t-xl border-b bg-background/85 px-4 backdrop-blur">
      <SidebarTrigger className="-ml-1 md:hidden" />
      <Separator orientation="vertical" className="mr-1 data-[orientation=vertical]:h-4 md:hidden" />
      <Breadcrumb>
        <BreadcrumbList>
          <BreadcrumbItem className="hidden sm:block">{info.group}</BreadcrumbItem>
          <BreadcrumbSeparator className="hidden sm:block" />
          <BreadcrumbItem>
            <BreadcrumbPage>{info.title}</BreadcrumbPage>
          </BreadcrumbItem>
        </BreadcrumbList>
      </Breadcrumb>
      <div className="ml-auto flex items-center gap-2">
        <Button variant="outline" size="sm" className="hidden w-52 justify-start text-muted-foreground md:flex" onClick={onSearch}>
          <Search />
          搜索页面
          <Kbd className="ml-auto">⌘K</Kbd>
        </Button>
        <Button variant="ghost" size="icon" className="md:hidden" onClick={onSearch} aria-label="搜索页面">
          <Search />
        </Button>
        <Tooltip>
          <TooltipTrigger asChild>
            <Button variant="ghost" size="sm" asChild>
              <a href={legacyUrl(page)}>
                <ExternalLink />
                <span className="hidden lg:inline">旧版</span>
              </a>
            </Button>
          </TooltipTrigger>
          <TooltipContent>在旧版后台打开这一页</TooltipContent>
        </Tooltip>
        <ToggleGroup
          type="single"
          size="sm"
          variant="outline"
          value={theme || "system"}
          onValueChange={(v) => v && setTheme(v)}
          aria-label="界面颜色"
          className="hidden sm:flex"
        >
          <ToggleGroupItem value="system" aria-label="跟随系统">
            <Monitor />
          </ToggleGroupItem>
          <ToggleGroupItem value="light" aria-label="浅色">
            <Sun />
          </ToggleGroupItem>
          <ToggleGroupItem value="dark" aria-label="深色">
            <Moon />
          </ToggleGroupItem>
        </ToggleGroup>
      </div>
    </header>
  )
}
