// 还没搬到新后台的页面：说清楚，一键去旧后台的同一页
import { ArrowUpRight, Construction } from "lucide-react"
import { Button } from "@/components/ui/button"
import { Empty, EmptyContent, EmptyDescription, EmptyHeader, EmptyMedia, EmptyTitle } from "@/components/ui/empty"
import { legacyUrl, PAGES } from "@/lib/pages"

export function LegacyPage({ page }: { page: string }) {
  const info = PAGES[page]
  return (
    <div className="flex flex-1 items-center justify-center p-6">
      <Empty className="max-w-md border">
        <EmptyHeader>
          <EmptyMedia variant="icon">
            <info.icon />
          </EmptyMedia>
          <EmptyTitle>「{info.title}」还在搬到新后台</EmptyTitle>
          <EmptyDescription>
            {info.hint ? `${info.hint}。` : ""}这一页暂时在旧版后台里，功能完全一样，设置也是同一份。
          </EmptyDescription>
        </EmptyHeader>
        <EmptyContent>
          <Button asChild>
            <a href={legacyUrl(page)}>
              在旧版后台打开
              <ArrowUpRight />
            </a>
          </Button>
          <p className="flex items-center gap-1.5 text-xs text-muted-foreground">
            <Construction className="size-3.5" />
            已经搬好的页面在侧栏里没有「旧版」字样
          </p>
        </EmptyContent>
      </Empty>
    </div>
  )
}
