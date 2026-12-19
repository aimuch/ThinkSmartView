// 登录 / 第一次设密码：版式来自 shadcnblocks login2（居中卡片），换成小麦网关的接口和中文。
import { Loader2, Wheat } from "lucide-react"
import { type FormEvent, useState } from "react"
import { Alert, AlertDescription } from "@/components/ui/alert"
import { Button } from "@/components/ui/button"
import { Checkbox } from "@/components/ui/checkbox"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { api, type AdminState } from "@/lib/api"

const MIN = 6   // 和网关 core/admin/auth.py 的 MIN_PASSWORD_LENGTH 一致

export function LoginView({ state, onDone }: { state: AdminState; onDone: () => void }) {
  const setup = state.needs_setup
  const [password, setPassword] = useState("")
  const [again, setAgain] = useState("")
  const [remember, setRemember] = useState(true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState("")

  async function submit(e: FormEvent) {
    e.preventDefault()
    setError("")
    if (setup && password.length < MIN) return setError(`密码至少 ${MIN} 位`)
    if (setup && password !== again) return setError("两次输入的密码不一样")
    setBusy(true)
    try {
      await api(setup ? "setup" : "login", { password, remember })
      onDone()
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="relative flex min-h-svh items-center justify-center overflow-hidden bg-muted/60 px-4">
      <div
        aria-hidden
        className="pointer-events-none absolute -top-40 left-1/2 size-[640px] -translate-x-1/2 rounded-full bg-primary/15 blur-3xl"
      />
      <div className="relative flex w-full max-w-sm flex-col items-center gap-6">
        <div className="flex items-center gap-3">
          <div className="flex size-11 items-center justify-center rounded-xl bg-gradient-to-br from-sky-400 to-primary text-primary-foreground shadow-md">
            <Wheat className="size-6" />
          </div>
          <div className="leading-tight">
            <div className="text-lg font-semibold">{state.brand?.name || "小麦网关"}</div>
            <div className="text-sm text-muted-foreground">管理后台</div>
          </div>
        </div>
        <form
          onSubmit={submit}
          className="flex w-full flex-col gap-4 rounded-xl border bg-background px-6 py-7 shadow-lg shadow-black/5"
        >
          <div className="space-y-1">
            <h1 className="text-xl font-semibold">{setup ? "先设一个后台密码" : "登录"}</h1>
            <p className="text-sm text-muted-foreground">
              {setup ? "以后进后台都要用它，至少 6 位。" : "输入后台密码。"}
            </p>
          </div>
          <div className="flex flex-col gap-2">
            <Label htmlFor="pw">密码</Label>
            <Input id="pw" type="password" autoFocus autoComplete={setup ? "new-password" : "current-password"} value={password} onChange={(e) => setPassword(e.target.value)} required />
          </div>
          {setup && (
            <div className="flex flex-col gap-2">
              <Label htmlFor="pw2">再输一次</Label>
              <Input id="pw2" type="password" autoComplete="new-password" value={again} onChange={(e) => setAgain(e.target.value)} required />
            </div>
          )}
          <Label className="font-normal text-muted-foreground">
            <Checkbox checked={remember} onCheckedChange={(v) => setRemember(v === true)} />
            保持登录 30 天
          </Label>
          {error && (
            <Alert variant="destructive">
              <AlertDescription>{error}</AlertDescription>
            </Alert>
          )}
          <Button type="submit" className="w-full" disabled={busy}>
            {busy && <Loader2 className="animate-spin" />}
            {setup ? "设好，进入后台" : "登录"}
          </Button>
        </form>
        <p className="text-center text-sm text-muted-foreground">
          {state.online ? `现在有 ${state.online} 台设备在线` : "现在没有设备在线"} · {state.host}
        </p>
      </div>
    </section>
  )
}
