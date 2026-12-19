import { useEffect, useState } from "react"
import { PAGES } from "@/lib/pages"

// 地址和旧后台一样：#status、#devices（后面可以带 /子页）
const read = () => {
  const id = location.hash.slice(1).split("/")[0]
  return PAGES[id] ? id : "status"
}

export function useHashPage(): [string, (id: string) => void] {
  const [page, setPage] = useState(read)
  useEffect(() => {
    const on = () => setPage(read())
    addEventListener("hashchange", on)
    return () => removeEventListener("hashchange", on)
  }, [])
  return [page, (id) => (location.hash = `#${id}`)]
}
