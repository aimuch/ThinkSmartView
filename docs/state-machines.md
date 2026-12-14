# 隐式状态机清单

这里列出代码里「没有写成状态机、但实际上就是状态机」的地方：几个布尔值或字段合起来决定现在处在哪个阶段，
由好几处代码各自改。每一节写明：状态存在哪、谁会改、要守住的规矩、已经出过的问题，以及排查时看什么。

改这些地方之前先读对应的一节；新加一个会改这些状态的入口时，照「规矩」那几条检查一遍。

更新于 2026-12-14，客户端 0.1.743，系统层 0.2.32。[运行状态索引](state-index.md)按设备界面、兼容页、客户端、系统层、网关、后台与讲题拆分，共 235 项，包含隐式状态、已有显式状态及它们之间的衔接。每项提供稳定 ID、源码锚点、典型路径和需要验证的约束。

## 0.1.740 至 0.1.741 按风险与收益实施的顺序

先消除会漏响、串话或持续占用硬件的竞态，再收紧跨进程反馈和前台刷新。每个资源由一个对象负责，跨越异步等待前先完成状态切换，返回时检查对象是否仍是当前实例。索引中的 227 项包含已有的显式流程和只读投影，分批迁移只针对状态分散且有明确失败场景的路径。

| 优先级与入口 | 用户可见风险和处理 | 关键异常与竞态回归 |
|---|---|---|
| P0 · `client.ring` | 停止或贪睡一旦生效就封闭本组。释放期间暂不取走下一批提醒。完成与贪睡一次保存，响铃中按类别记住最后加入时间。 | `test_alarms.py` 覆盖同一轮停止与新到期、竞争贪睡、请求取消、保存和播放器失败、迟到的合成音频。 |
| P0 · `client.call`、`hub.call` | 挂断先解除本次通话的占用，清理完成后不能改动下一通。网关转发接听最多等 8 秒，只有振铃时接受超时事件。 | 两端 `test_intercom.py` 覆盖已排队超时、迟到应答、重复操作、投递失败、取消与新来电交错。 |
| P0 · `client.camera`、`client.bridge` | 并发预览与拍照共用采集进程。延迟关桥和重新启桥串行化，取消时归还占用。 | `test_camera.py` 覆盖同时启动、取消启动者或等待者、关桥期间重新申请。 |
| P1 · `hub.wake` | 每轮沿用第一份请求确定的截止点。超时兜底和正常回调共用一次裁决，收集时同一设备最后一个等待者取消才撤回。 | `test_wake_arbiter.py` 覆盖计时器丢失、迟到、配置变更、非有限分数和重复请求取消。网关不可达时客户端仍走原本的离线策略。 |
| P1 · `ui.stream` 与屏幕回报 | 重连后拒收旧心跳、快照与错误事件，排队新报告时立即让旧重试作废。智能体只读当前连接的有效回报。 | `scripts/check-ui.py` 模拟迟到的连接事件，`test_page_state.py` 检查连接归属和顺序。 |
| P1 · `ui.agenda` | 以最近到期点或本地午夜为缓存期限。跨分钟保留时间线节点，仅修改需要变化的相对时间。 | `test_agenda.py` 检查回拨、跨日、数据替换、到期。双浏览器及双机对照见[性能记录](ui-review.md)。 |
| P1 · `client.audio`、`client.aec` | 保持每秒 50 块的参考时序，减少静音输出计算。 | `test_player.py` 检查输出缓冲复用、采集停顿、静音和残缺块。两台真机复测 `scripts/check-audio-cpu.py`。 |

客户端用例位于 `client/tests`，网关用例位于 `server/main/xiaozhi-server/tests/core`。排查时先区分「网关已转发接听」与「设备媒体已连通」，二者分别对应 `connected` 和 `talking`。同样，响应取消不能撤销已经被响铃任务接收的贪睡请求。存储失败时记录错误并放行下一轮，不能据此认定贪睡已持久化。

## 0.1.742 与系统层 0.2.32

| 入口 | 状态归属与故障边界 | 回归用例 |
|---|---|---|
| `client.listen` | `Listening` 为每轮分配序号。等回复、等播放排空、通知网关和上传分开处理。打断、关麦或换轮后，旧任务即便完成也不能再开始上传。 | `client/tests/test_transition_races.py` 覆盖发送过程中打断、掉线、关麦、失败、取消，以及上一轮结束时新问题已到达。 |
| `client.maintenance`、`client.auto-update`、`client.power` | `Maintenance` 在首次等待前确定操作。安装排队也占用设备，相同的电源操作共用检查，另一项被拒绝。夜间更新窗口为 03:30 至 04:30，不含结束时间。播放中或提醒临近时延后。成功提交才记住当天日期。 | `client/tests/test_power.py` 和 `test_transition_races.py` 覆盖请求取消、更新服务状态滞后、安装与电源交错、重复请求、失败恢复与重启后当日去重。 |
| `system.recovery` | 更新器先持久化回滚标记，再恢复旧版本和链接。再次中断后沿原路径继续，保存终态后清理记录。记录冲突、损坏或缺少备份时保留现场，排查前不要手动删除待恢复文件。 | `system/update/test_thinksmart_update.py` 和 `test_system_layer.py` 模拟切换前后及旧版复检中断、异常记录与备份损坏。 |
| `admin.replay`、`hub.replay` | [运行回看](runtime-replay.md)按小时联动历史数据。刷新失败保留上次结果，离开后晚到的请求不能改写新页面。 | 网关 `tests/core/test_health.py`、`tests/admin/test_admin.py` 和 `scripts/check-ui.py` 覆盖权限、小时边界、旧记录归属和页面交互。 |

## 0.1.743 远程设备管理

远程操作分三处维护。[网关](../server/main/xiaozhi-server/core/admin/device_actions.py)管理短时确认、队列和回执，[客户端](../client/thinksmart_client/remote_control.py)核对目标和占用，[后台](../server/main/xiaozhi-server/core/admin/static/ui/fleet.js)只显示已确认的进度。详见[操作与恢复](device-management.md)。客户端 `test_remote_control.py`、网关 `test_device_actions.py` 分别验证传输层两端，`scripts/check-ui.py` 验证跨设备切换和取消操作。

## 找到要改的入口

在仓库根目录执行，使用 Python 标准库，无需启动服务。

```sh
python3 scripts/check-states.py
python3 scripts/check-states.py --find 响铃
python3 scripts/check-states.py --find client.turn --json
python3 scripts/check-states.py --flags --find app.py
python3 scripts/check-states.py --scan --json
```

默认检查 ID 唯一、文件存在、代码锚点和转换描述。JSON 输出的行号由源码即时定位，重构前后都可使用。`--flags` 从 Python AST 提取多次赋字符串、布尔或空值的属性，从 JS 和 HTML 提取部分属性赋值及定时器。`--scan` 过滤已有索引的文件，列出需要人工检查的新文件。对已登记文件新增字段，用 `--flags` 复查。运行时无需扫描，也不引入状态机框架。

覆盖目标是本仓库部署的应用路径。排除测试、演示、第三方前端库、农历依赖、未部署的上游管理端和数字人项目。扫描不能穷举动态字段、隐式时间条件、跨进程时序和硬件竞态。检查通过表示索引可定位，行为仍须按用例验证。新功能先找出谁拥有状态、可被什么中断、恢复后哪些旧请求应作废，再修改对应入口和用例。

| 改动 | 验证 |
|---|---|
| 层级、待机、语音导航、慢请求取消 | `scripts/check-ui.py` 与 `scripts/check-kiosk.py` |
| 屏幕连接、历史、智能体读回 | `client/tests/test_page_state.py`、`test_robustness.py` |
| 对话和播音中断 | `client/tests/test_barge_in.py` |
| 跨日、月末、节假日与贪睡 | `client/tests/test_agenda.py`、`test_alarms.py` |
| 网关导航和权限 | `scripts/check-ui.py` 与网关后台测试 |

## 智能体如何使用设备反馈

`self.screen.open_page` 返回 `status=requested` 只表示已下发。响铃、关机、网络切换或未提交录音可能阻止立即显示。需要确认时，等待页面稳定后调用一次 `self.screen.get_state`。工具与设备本地 `GET /api/page-state` 的 `runtime` 共用一个只读投影。

- `screen=reported` 表示当前 v2 事件流已收到有效页面名，`visible` 为页面未隐藏且未标记熄屏。它不能证明用户目视确认，也不能保证网络中断已被检测。断开或未知页面返回 `unknown`，不要自动重发有副作用的命令。
- `view=main/home` 是仪表盘首页，`home` 是家居，`settings/search` 表示搜索，`ring` 表示响铃层。只投影白名单内的页面，不返回页面内容、用户输入、历史、联系人或提醒文字。
- `turn` 在五个对话阶段上补充 `interrupting`、`recognising`，前者优先。`uploading`、`ringing` 分别来自客户端的音频上传和响铃状态。读取无需额外采集硬件信息。
- 本地接口保留 `view`、`since`、`recent`，断开后仍可查上次记录。v2 通过 `/events?screen=v2` 获取连接标识，最新连接接管上报。普通 `/events` 只读观察不接管。乱序和过期请求返回 409。同页同可见性去重，最多保留 20 条。

## 总览

| # | 状态机 | 状态存在哪 | 有没有一个地方能看到「现在是哪一个」 |
|---|---|---|---|
| 1 | 屏幕上是哪一页 | 页面：各 `.sheet` 的 `on`、`#standby[hidden]`、`body[data-dash]`、`body.fresh` | 有：`screen.js` 算出来，`GET /api/page-state`、日志 `page view:` |
| 2 | 仪表盘页签和对话时自动切页 | 页面 `dash.js` 的 `D.tab`、`D.talk`、`D.idleAt` | 包含在 1 里（`main/<页签>`） |
| 3 | 首页放不放得下 | 页面 `body.home-tight` | 没有（只是排版） |
| 4 | 一轮对话 | 客户端 `Client.state` 加十来个标志 | 部分：`Client.status()`（`state`、`uploading`、`recognising`） |
| 5 | 和网关的连接 | 客户端 `hub.connected`、`reconnect_after_reply` | `/api/health` 的 `hub` |
| 6 | 屏幕亮、暗、熄 | 客户端 `device.Screen`、系统层 idle-blanker、接近 / 光线守护进程 | 分散：`$XDG_RUNTIME_DIR/thinksmart-screen-state.json`、`thinksmart-proximity.json` |
| 7 | 谁在用喇叭和音量 | 客户端 `held_volume`、`sleep_saved_volume`、`preview`、`ring` | 没有 |
| 8 | 网关上的会话和缓存 | 网关：机柜 cookie、天气缓存、米家会话 | 分散，见各节 |

---

## 1. 屏幕上是哪一页

页面由 `screen.js` 从实际打开的面板、弹层、待机页、响铃与仪表盘推导前台。多层并存时读取 CSS 层级，同级按文档顺序。设置搜索、设置分类和工作台页签分别报告。没有覆盖层时使用 `main/<页签>`，普通布局使用 `main/welcome` 或 `main/convo`。

`screenchange` 提供 `view`、`from` 和 `visible`，包括同页熄屏和恢复。页面立即响应，稳定 60 毫秒后才上报。性能详情、系统摘要和 USB 刷新由 `settings.js` 的 `pollPanel` 负责，退出中止请求，重新进入立即刷新。倒计时读取前台缓存，不再每秒查询所有面板。添加新层时同步检查 `opened`、观察列表、CSS 层级、`screen_state.VIEWS` 和遮挡恢复测试。

**出过的问题**：从工作台切回「对话」页时，时钟压在了页签上（0.1.701 修好，见第 3 节）。

## 2. 仪表盘页签和对话时自动切页（`dash.js`）

```mermaid
stateDiagram-v2
    [*] --> 默认页: 页面打开（looks.dash_default）
    默认页 --> 点哪页是哪页: 点页签
    点哪页是哪页 --> 对话中: 叫醒、在想、在说、拍照（D.talk=true）
    对话中 --> 对话中: 还在说（D.idleAt 清零）
    对话中 --> 点哪页是哪页: 回到待机 8 秒（D.talk=false）
    对话中 --> 点哪页是哪页: 点页签（D.talk=false）
```

**规矩**：显示哪一页是 `D.talk ? 'chat' : D.tab`，统一在 `apply()` 里算。别的代码要切页签，调 `setTab()`，
不要直接改 `body.dataset.dash`。

**注意**：对话开始时，如果工作台、家居这类全屏层开着，`D.talk` 切换的是它们**下面**的页签。
开始听的时候，这些层由 `window.miAutoClose` 收起：`home.js` 先定义，`work.js` 再把它包一层，
所以收起的顺序取决于脚本加载的顺序。

## 3. 首页放不放得下（`home.js` 的 `fitHome`）

**状态**：`body.home-tight` 表示首页放不下，这时收起「试试这样问我」。

**规矩**
- 只在 `#welcome` 露着、有高度时才量；露出来、或者里面某一块变高变矮时，由 `ResizeObserver` 重新量（0.1.701 起）。
- `.welcome` 放得下时上下居中，放不下时从顶上开始排，多出来的部分在下面（用前后两个伸缩的空白撑开；
  不能用 `justify-content: center`，它会把内容往上挤出去）。

**出过的问题**：以前首页被工作台盖着时也在量，量出 0，就当成放得下、去掉了 `home-tight`。
切回来以后内容比屏幕高，又是居中排的，整块往上溢出，时钟压到了页签栏上（2026-11-19 的照片）。

## 4. 一轮对话（`app.py`）

`Client.state` 有五个值：`idle`、`connecting`、`listening`、`thinking`、`speaking`，只由 `set_state()` 改。
细一点的阶段由这些标志一起决定：

| 标志 | 意思 | 置上 | 清掉 |
|---|---|---|---|
| `uploading` | 正在把麦克风的声音发给网关 | `start_listening` | `stop_uploading`、`abort`（还在识别时）、`end` |
| `vad_ended` | 网关说这句说完了，在识别（这时唤醒词也算打断） | 收到网关的说完消息 | 识别出字、`start_listening`、`abort`、断开 |
| `awaiting_text` | 客户端到点关了麦克风，网关还在识别 | `deadline` 到了 | 识别出字或没听到、`start_listening`、`abort` |
| `recognising` | 页面上显示「在识别」 | 说完以后 | 识别出字、`abort`、`set_state` 换状态时 |
| `listen_after_reply` | 回答念完后重新打开麦克风 | 识别出字、关上麦克风等回答时（播报、网关自己开口时也是） | 回答结束时 `wants_follow_up` 说不接着听、`_listen_after_reply` 用掉、`abort`、`end` |
| `deadline` | 接着听最多听到什么时候 | `wake`、`_listen_after_reply` | `stop_uploading`、`end` |
| `mute_audio` | 丢掉还在路上的旧回答声音 | `abort` | 下一段回答开始（`tts start`）、重连、断开 |
| `abort_pending`、`aborted_at` | 打断了，等网关确认 | `abort` | 网关确认（它的 `tts stop`）、断开；`aborted_at` 在下一次开始听时清 |
| `hub_pending` | 网关说「说完了」，还没给识别结果（字或「没听到」） | 收到网关的说完消息 | 识别出字或没听到、`start_listening`、`abort` |

```mermaid
stateDiagram-v2
    idle --> connecting: 唤醒词 / 按钮（ensure_connected）
    connecting --> listening: 连上（start_listening）
    connecting --> idle: 连不上（转离线命令）
    listening --> thinking: 说完、识别出字
    listening --> idle: 等到 deadline 也没说（stop_uploading，提示没听清）
    thinking --> speaking: 第一段回答声音
    speaking --> listening: 念完且 listen_after_reply（接着听）
    speaking --> idle: 念完，不接着听
    thinking --> listening: 打断（abort），而且还在发声音
    speaking --> listening: 唤醒词打断（abort 后马上重新开始听）
    thinking --> idle: 打断（abort）
    speaking --> idle: 打断（abort）/ 结束对话（end）
```

**规矩**
- 打断一律走 `abort()`，结束对话一律走 `end()`。这两处统一清标志：新加的「这一轮」标志，两处都要清。
- `in_turn()` 决定唤醒词算不算打断：`thinking` 或 `speaking`，或者已经说完在识别，而且连着网关。
- `_listen_after_reply` 等回答真正念完才开始接着听（不然会把回答的尾巴发回网关）；等的时候如果被唤醒、
  打断或结束，就什么都不做。

**为什么没改成显式状态机**：这一块有 380 多个测试守着，线上也跑稳了。重写的风险大于好处。
暂时先把规矩写在这里；以后要新增阶段（比如「在念问候语」）时，再把这些标志收进一个「这一轮」对象，一次清掉。

## 5. 和网关的连接

叫醒时才连（`ensure_connected`），一段时间不说话网关就断开（日志 `hub connection closed`）。翻译模式在回答完以后，
要换参数重连（`reconnect_after_reply`）。断开时 `_on_closed` 收尾：正在听、正在想的这一轮会回到 `idle`。

## 6. 屏幕亮、暗、熄

有三方在动背光，各自守着一部分：

| 谁 | 管什么 | 状态在哪 |
|---|---|---|
| 客户端 `device.Screen` | 用户设的亮度、睡眠时段调暗、对话 / 闹钟 / 看照片 / 看视频时一直亮着（`held`、`ringing`、`showing`、`watching`） | 写提示文件给系统层 |
| 系统层 `idle-blanker` | 多久没碰就熄屏、熄屏后的亮度、关灯熄屏（`LightGate`） | `$XDG_RUNTIME_DIR/thinksmart-screen-state.json`（`blanked`、`blank`） |
| 接近、触摸、光线守护进程 | 走近亮屏（`Gate`，按开机时的读数校准）、碰一下亮屏、测光 | `thinksmart-proximity.json`（`baseline`、`threshold`、`lux`） |

**规矩**：客户端只写「想要什么」（提示文件），由系统层决定背光，客户端再读回来；客户端不直接写背光。
熄屏时保留事件连接，`body.screen-dark` 暂停装饰动画和前台轮询。

## 7. 谁在用喇叭和音量

| 谁占着 | 记下原来的音量 | 断电、崩溃后怎么还原 |
|---|---|---|
| 闹钟响、试听铃声（`_hold_speaker`） | `held_volume`，同时写 `ring-state.json` | 启动时 `_restore_volume` 读这个文件，还原 |
| 睡眠时段（`_sleep_volume`） | `sleep_saved_volume` 写进 config.json | `_apply_sleep`：在时段里重启就补上，过了时段才重启就还原 |

**规矩**：改音量的入口统一走 `set_volume()`（带 `source`）。占用喇叭要成对：`_hold_speaker` 对 `_release_speaker`。

**注意**：设备没有电池时钟。断电重启后，时间先回到上次存下的时刻，大约一分钟后才对上网络时间，
所以「在不在睡眠时段」会先算错一次，再改回来；闹钟要等日志里出现 `system clock synchronised` 才开。

## 8. 网关上的几个会话和缓存

- **机柜（rack-screen）**：网关用登录密码换 cookie。代理请求遇到 401 或被跳到 `/login`，就重新登录一次再请求
  （`core/integrations/webproxy.py`、`rack.session`）。
- **天气**：上一次取到的结果存在 `data/.today-weather.json`，12 小时内连不上天气服务就照旧给，标上「N 分钟前的」。
  设备拿到空结果时不覆盖原来的，2 分钟后再取。
- **米家**：会话过期时，小米返回 `code 0` 加空结果，客户端把这种情况当作过期，提示重新扫码。

## 排查时先看什么

```bash
curl -s 127.0.0.1:8090/api/page-state      # 屏幕上是哪一页、最近 20 次
curl -s 127.0.0.1:8090/api/health          # 版本、音频、网关连没连
journalctl -u thinksmart-client -n 100 | grep -E "state:|page view:|abort|after the reply"
cat $XDG_RUNTIME_DIR/thinksmart-screen-state.json $XDG_RUNTIME_DIR/thinksmart-proximity.json
```
