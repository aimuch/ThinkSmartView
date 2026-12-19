// ⌘K / Ctrl+K 找页面（旧后台也有这个快捷键）
import { useEffect } from "react"
import {
  CommandDialog, CommandEmpty, CommandGroup, CommandInput, CommandItem, CommandList, CommandShortcut,
} from "@/components/ui/command"
import { GROUPS } from "@/lib/pages"

export function CommandMenu({ open, onOpenChange, go }: { open: boolean; onOpenChange: (v: boolean) => void; go: (id: string) => void }) {
  useEffect(() => {
    const down = (e: KeyboardEvent) => {
      if (e.key.toLowerCase() === "k" && (e.metaKey || e.ctrlKey)) {
        e.preventDefault()
        onOpenChange(!open)
      }
    }
    addEventListener("keydown", down)
    return () => removeEventListener("keydown", down)
  }, [open, onOpenChange])

  return (
    <CommandDialog open={open} onOpenChange={onOpenChange} title="搜索页面" description="输入页面名称或功能">
      <CommandInput placeholder="搜索页面，比如「设备」「音色」「备份」…" />
      <CommandList>
        <CommandEmpty>没有找到</CommandEmpty>
        {GROUPS.map((g) => (
          <CommandGroup key={g.title} heading={g.title}>
            {g.pages.map((p) => (
              <CommandItem
                key={p.id}
                value={`${p.title} ${p.id} ${p.hint || ""} ${g.title}`}
                onSelect={() => {
                  onOpenChange(false)
                  go(p.id)
                }}
              >
                <p.icon />
                {p.title}
                {!p.ready && <CommandShortcut>旧版</CommandShortcut>}
              </CommandItem>
            ))}
          </CommandGroup>
        ))}
      </CommandList>
    </CommandDialog>
  )
}
