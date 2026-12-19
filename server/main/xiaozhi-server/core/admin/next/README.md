# 小麦网关 · 新后台

React + Tailwind v4 + shadcn/ui（Radix，Nova 预设），外壳、指标卡、登录页改自 shadcnblocks 的
application-shell2、dashboard3、login2。网关在 `/admin/next` 提供（`core/admin/admin_handler.py` 的
`handle_next`），登录和接口与旧后台 `/admin` 共用。还没搬过来的页面在新后台里一键跳到旧后台的同一页。

```bash
# Node 22.12 以上（本机用 Homebrew 的 node）
pnpm install
ADMIN_TARGET=http://127.0.0.1:26700 pnpm dev   # 接口转到网关（ssh -L 26700:127.0.0.1:16688 网关）
pnpm build                                      # 构建到 ../static/next，构建产物要提交（网关上不装 node）
```

加组件：`pnpm dlx shadcn@latest add @shadcn/<名字>`；shadcnblocks 的块要先在环境变量里有
`SHADCNBLOCKS_API_KEY`（components.json 里的 `@shadcnblocks` 用它）。

搬一页：在 `src/lib/pages.ts` 把它标 `ready: true`，在 `src/pages/` 写页面，在 `src/App.tsx` 接上。
