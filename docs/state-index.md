# 运行状态索引

一行代表一个可单独切换的行为或一组共享同一协议的实现。箭头描述典型路径，最后一列是修改时要验证的约束或恢复动作，包含尚未自动验证的设计目标。唤醒和通话可以与屏幕、音量同时变化。不要把各行相乘生成一张大表。

入口相对于 `client/web`（兼容页）、`client/web/v2`、`client/thinksmart_client`、`system` 或 `server/main/xiaozhi-server` 下的 `core`、`core/admin/static`、`tutor`。运行 `python3 scripts/check-states.py --find ring --json` 可得到仓库路径和锚点首次出现的行号。[状态说明与排查方法](state-machines.md)列出验证入口和范围。

## 设备界面

| ID | 入口 | 典型转换 | 约束和恢复 |
|---|---|---|---|
| ui.stream | app.js#streamState | idle→connecting→open→backoff→connecting | 只有当前连接的事件、心跳和重试有效，进程版本变化要重载 |
| ui.ptt | app.js#ptt | 按下→持续上传→松开或取消 | 不得漏发释放 |
| ui.front | screen.js#compute | 主屏→面板→中断→原面板 | 层级优先，同级按 DOM 顺序 |
| ui.calm | screen.js#applyCalm | 活跃→遮挡或静置→恢复 | 熄屏时停装饰动画 |
| ui.dashboard | dash.js#watchTalk | 用户页签→对话→空闲返回 | 保留原选择，手动切换优先 |
| ui.calendar | dash.js#plan | 本月→选日→下月→回今天 | 切月清过期选中，保留可用焦点 |
| ui.agenda | agenda.js#createAgendaCache | 建立索引→复用→到期或失效→重建 | 仅相对时间变化时保留节点，数据替换、跨日、时差变化和回拨须失效 |
| ui.layout | home.js#fitHome | 常规→紧凑→常规 | 隐藏时不测布局 |
| ui.search | find-settings.js#jump | 分类→搜索→匹配或无结果→定位 | 退出清键盘和标记，语音切页清查询 |
| ui.settings | settings.js#refreshPane | 关闭→分类→换页→关闭 | 同一次开启避免重复加载 |
| ui.poll | settings.js#pollPanel | 显示→请求→等待→覆盖取消 | 无并发积压，重入立即刷新 |
| ui.shutdown | settings.js#powerChoice | 待命→确认关机或重启→执行或撤销 | 切换动作、离开设置或五秒超时后撤销，连点不确认 |
| ui.timezone | settings.js#tzLoad | 拉取→选择→提交→重载或延期 | 通话中避免强制重载 |
| ui.wake-word | device-settings.js#ww | 录音→识别→选择→保存或重置 | 等待时不重入 |
| ui.brightness | device-settings.js#renderBright | 自动→手动→跟随环境 | 不能回写过期滑块值 |
| ui.wifi | network.js#closeWifi | 扫描→选择→连接→成功或回滚 | 等待网络切换时保留进度 |
| ui.avatar | pack.js#pk | 载入→预览→选择或退出 | 已选与当前预览分开 |
| ui.standby | appearance.js#showStandby | 活动→空闲或强制→待机→唤醒 | 退出清时钟与换片定时器 |
| ui.saver | saver.js#_ft | 表盘启用→计时→更换或停用 | 旧表盘停止刷新 |
| ui.broadcast | schedule.js#bc | 录制→解析→编辑或撤销 | 忙时不重复提交 |
| ui.ring | schedule.js#renderRing | 待响→响铃→停止或稍后 | 响铃控件高于视频，结束后回原层 |
| ui.timer | schedule.js#tickAlarms | 运行→隐藏→回前台校时 | 以截止时刻计算，保留节点 |
| ui.camera | camera.js#camArm | 取景→倒计时→拍照或取消 | 退出清定时器及过期令牌 |
| ui.slides | camera.js#renderSlides | 轮播→手势切换→超时关闭 | 关闭后停止切图 |
| ui.music | media.js#muTick | 播放→暂停或隐藏→恢复 | 不刷新被遮挡的进度条 |
| ui.video | media.js#vidDuck | 播放→对话降音或响铃静音→恢复 | 响铃优先于对话 |
| ui.mi | home.js#openHome | 登录→设备→详情→确认 | 关闭详情要撤销未决确认 |
| ui.ha | home.js#haPoll | 切到 HA→轮询→切源或遮挡 | 仅前台轮询 |
| ui.work | work.js#renderWork | 选择来源→展示→隐藏保温→释放 | 过期框架释放，拖动时避免重绘 |
| ui.undo | work.js#deskDo | 勾选→撤销窗口→提交或撤销 | 一项最多提交一次 |
| ui.clone | wf.js#openClone | 录音→试听→提交→完成 | 语音跳转保护未提交录音 |
| ui.navigation | wf.js#closeAll | 指令→退出旧层→进入目标 | 回首页与关闭当前页分开 |
| ui.tools | wf.js#openTools | 进入→子页交互→返回 | 消息来源匹配子窗口 |
| ui.countdowns | tools/countdowns.js#busy | 获取→编辑→保存或重试 | 防止双击写入 |
| ui.medication | tools/meds.js#act | 查询→变更→回读 | 操作结束恢复可点击 |
| ui.calculator | tools/index.html#justEval | 输入→求值→续算或重开 | 新输入区分运算符和数字 |
| ui.study-tools | tools/study_tools.js#ipaQuiz | 选题→作答→反馈→下一题 | 重开清理上一题反馈 |
| ui.exchange | tools/study_tools.js#fxFresh | 缓存→刷新→新值或离线 | 过期数据标记来源 |
| ui.weather | wf.js#openWx | 选城市→查询→展示或移除 | 删除确认对应原城市 |
| ui.focus | wf.js#renderFocusTick | 开始→暂停或倒计时→切阶段 | 关闭面板不结束专注 |
| ui.study | wf.js#renderStudyDay | 选日期→读取→切换日期 | 迟到结果不覆盖新选择 |
| ui.call | wf.js#renderCall | 振铃→通话计时→已结束 | 挂断清计时器 |
| ui.door | wf.js#doorNext | 打开→取图→重试或关闭 | 关闭后不再拉帧 |
| ui.follow | wf.js#windowTimer | 追问倒计时→继续聆听或结束 | 下一轮取消旧倒计时 |
| ui.airplay | wf.js#renderAirPlay | 播放→展开浮窗→控制或收起 | 编辑设备名保持输入 |
| ui.tutor | wf.js#openTutor | 加载→互动→关闭 | 关闭释放子页面 |
| ui.update | settings.js#renderUpdate | 可用→更新中→成功或失败 | 等待设备回报后显示结果 |
| ui.clock | tools/index.html#tickClock | 当前时区→刷新→跨日 | 按当地日期换算 |

## 兼容界面

| ID | 入口 | 典型转换 | 约束和恢复 |
|---|---|---|---|
| legacy.stream | app.js#connectEvents | 连接→快照→增量 | 旧版观察连接不抢占主屏上报 |
| legacy.voice | app.js#holdTimer | 按下→短按唤醒或长按讲话→释放 | 离开长按状态后停止上传 |
| legacy.volume | app.js#showVolume | 音量变化→显示→超时隐藏 | 新事件重新计时 |
| legacy.model | app.js#switchModel | 选模型→请求→线程更新 | 切换后消息匹配当前会话 |

## 客户端

| ID | 入口 | 典型转换 | 约束和恢复 |
|---|---|---|---|
| client.screen | screen_state.py#ScreenState | 未知→连接→确认→断开 | 拒绝过期流和乱序，历史限 20 项 |
| client.agent | mcp.py#PAGE_TOOLS | 请求→下发→按需读回 | 请求成功不能当成已显示 |
| client.turn | app.py#set_state | 空闲→连接→听→想→说→空闲 | 识别中和打断中按标志进一步区分 |
| client.barge | app.py#abort_pending | 打断→静音旧帧→确认→新一轮 | 旧回复不能串入新问题 |
| client.listen | listening.py#Listening | CLOSED→AFTER_REPLY→DRAINING→OPENING→UPLOADING | 切换轮次后旧请求不得打开麦克风，发送失败或取消回到空闲 |
| client.reconnect | app.py#reconnect_after_reply | 待切换→播完→重连 | 避免截断当前回答 |
| client.transport | hub.py#Hub | 建连→握手→收发→断开 | 断开结束旧任务 |
| client.wake | kws.py#Kws | 采样→命中→抑制→复位 | 连续音频避免重复唤醒 |
| client.verify | wake_verify.py#Verifier | 候选→复核→确认或拒绝 | 限制延迟，区分复核不可用 |
| client.audio | audio.py#Player | 缓冲→播放→排空或中断→恢复 | 非静音截断做淡出淡入，静音补齐后尾值为零 |
| client.aec | aec.py#feed_far | 播放参考入队→消回声或跳过→重取参考 | 输出缓冲可复用，参考必须独立，采集停顿时保留最新 50 块 |
| client.speaker | app.py#held_volume | 常态→试听或响铃→恢复 | 临时占用不覆盖常态值 |
| client.sleep | app.py#bright_in_sleep | 进入睡眠时段→手动覆盖→退出 | 保留用户亮度意图 |
| client.quiet | quiet.py#dnd_active | 普通→免打扰→到期 | 分别处理闹钟与提醒 |
| client.keys | device.py#Keys | 按下→短按或长按→释放 | 同次触发避免重复 |
| client.display | device.py#Screen | 亮→暗→熄→唤醒 | 与系统层同步亮度 |
| client.rotation | rotation.py#Rotation | 检测→连续稳定→应用 | 旋转操作互斥 |
| client.alarm | alarms.py#take_due | 待触发→响铃→完成或错过 | 未校时不提前判定错过 |
| client.ring | ring_state.py#Ring | starting→playing→stopping→releasing→finished | 首个停止或贪睡封闭本组，新到期项留给下一轮，归还扬声器和音量 |
| client.snooze | alarms.py#snooze | 响铃→稍后→重响→还原周期 | 保留原定日期 |
| client.calendar | recurrence.py#keys_on | 日期→日历标签→月界更新 | 日程、响铃和播报共用标签 |
| client.broadcast | broadcast.py#due | 等待→到点→发出或略过 | 同一时段不能重复播报 |
| client.gentle | gentle.py#Gentle | 等待→渐亮→响铃或取消 | 闹钟删除时撤回 |
| client.focus | focus.py#Focus | 专注→暂停→恢复→休息或停止 | 暂停保留剩余时间 |
| client.study | study.py#Study | 开启→采样→反馈或失败→自动关 | 禁用后停止采集 |
| client.cook | app.py#cooking | 开始→步骤推进→结束 | 结束时清除旧步骤 |
| client.player | media.py#Player | 启动→播放→切换或定时停止 | 完成事件属于当前播放 |
| client.queue | media.py#Queue | 排队→选曲→下一曲或结束 | 保留循环策略 |
| client.airplay | airplay.py#AirPlay | 安装→接收→暂停→会话结束 | 会话变化清除旧元数据 |
| client.bluetooth | bt.py#Bluetooth | 已连接→开始传输→中断 | 停止采集时释放进程 |
| client.pair | bt_helper.py#Helper | 开放配对→等待确认→过期 | 窗口结束清待决项 |
| client.ble | ble_node_helper.py#Node | 就绪→扫描→停止 | 停止后释放扫描资源 |
| client.node | hub_node.py#HubNode | 离线→注册→在线→重连 | 重连后重报能力 |
| client.home | mijia/service.py#MijiaService | 等待扫码→登录→失效→重新登录 | 登出清除会话 |
| client.camera | camera.py#Camera | idle→starting→running→cooling→stopping→idle | 预览和拍照共享一次启动，失败回退，旧进程不能写入新帧 |
| client.bridge | camera.py#bridge_hold | 首次占用→共享→延迟停止→空闲 | 重新申请和关桥互斥，取消申请归还计数 |
| client.photos | photos.py#Slides | 上传→展示→替换或超时 | 旧超时不能关掉新照片 |
| client.album | hub_album.py#HubAlbum | 同步→可用→更新或移除 | 不播放已删除项目 |
| client.photo-ask | app.py#photo_task | 等手机→收到图片→回答或取消 | 超时清理待答请求 |
| client.call | intercom.py#Intercom | idle→ringing→connecting→talking→ended→idle | 先摘掉旧通话再等待清理，迟到的回调不得改变新来电 |
| client.door | door.py#Door | 按铃→查看→延长或关闭 | 超时释放画面 |
| client.update | update.py#nightly_request | 发现→等待窗口→请求安装 | 忙时延后 |
| client.maintenance | update.py#Maintenance | ready→queued 或 checking_power→halting | 安装和电源操作在第一次异步等待前互斥，排队也算忙 |
| client.remote | remote_control.py#RemoteControl | 本机隧道心跳→核对设备及实例→检查占用→受理或拒绝 | 每个请求只执行一次，过期、换机和换进程失效，执行失败回报网关 |
| client.backup | backup.py#DeviceBackup | 保存→请求恢复→应用 | 恢复需匹配目标 |
| client.usb | usb.py#Usb | 切角色→挂载→导入→卸载 | 阻止同时导入 |
| client.watch | kiosk_watch.py#Watch | 在线→无页面→宽限→重开 | 短暂断连不重启 |
| client.toolbox | toolbox.py#_Idle | 活跃→空闲→回收 | 活动中保留资源 |
| client.medication | toolbox.py#_stop_med_alarm_reconcile | 计划变更→对账→同步 | 关闭时停止后台任务 |
| client.notes | daily.py#save_notes | 本地编辑→保存→重载 | 重载保持内容 |
| client.offline | app.py#offline_start | 连接失败→本地口令→退出 | 恢复后不重复执行 |
| client.translate | app.py#_reconnect_for_translate | 切模式→等播完→重连 | 新连接使用目标模式 |
| client.wake-arbiter | app.py#_claim_wake | 命中→申请→应答或让出 | 多设备避免重复响应 |
| client.alert | app.py#_raise_alert | 发现异常→提示→消除 | 避免同事件重复推送 |
| client.reports | app.py#play_reports | 待播→等待空闲→播放 | 睡眠与免打扰约束 |
| client.task | app.py#_due_tasks | 等待→命中→执行或错过 | 一次任务不能按天重复 |
| client.lists | app.py#_sync_list_alarms | 更新清单→同步提醒→完成后撤销 | 避免重复安排 |
| client.integrations | app.py#_integrations_loop | 后台→前台加速→后台 | 离页切回低频刷新 |
| client.history | app.py#load_history | 本地卡片→合并网关历史→清除 | 设备和模型分离 |
| client.greeting | app.py#_ask_greeting | 唤醒→检查条件→问候或略过 | 一次唤醒最多一次问候 |
| client.child | kids.py#blocked | 允许→达到上限或就寝→解锁 | 本地日期变化重算时长 |
| client.clone | app.py#clone_record_start | 开始录制→结束→上传或取消 | 退出清录音状态 |
| client.avatar | app.py#avatar_use | 获取素材→生成→应用或放弃 | 不替换未确认形象 |
| client.auto-update | app.py#_auto_update_tick | 夜间窗口→检查占用和临近提醒→排队或延后 | 仅提交成功后记录本地日期，重启后不重复提交 |
| client.power | app.py#power_off | 确认→检查更新→关机或重启→失败恢复 | 重复请求共享检查结果，不允许中途改变动作 |
| client.audition | app.py#preview_tone | 临时调音量→试听→取消或恢复 | 不能覆盖响铃音量 |
| client.vocab | toolbox.py#get_dict_lookup | 查词→缓存或请求→展示 | 结果匹配查询词 |
| client.fx | toolbox.py#_set_fx_memo | 命中→失效→拉取或退避 | 失败不反复并发请求 |
| client.countdowns | toolbox.py#CountdownStore | 创建→置顶或更新→到日或移除 | 本地日期决定倒数天数 |

## 系统层

| ID | 入口 | 典型转换 | 约束和恢复 |
|---|---|---|---|
| system.tap | kiosk/tapguard.js#lift | 按下→滑动或抬起→过滤补发 | 滑动和长按不合成第二次点击 |
| system.keyboard | kiosk/keyboard.js#_tap | 聚焦→输入→失焦收起 | 不遮住输入目标 |
| system.welcome | kiosk/welcome.html#saved | 首次配网→选择→提交或返回 | 已保存网络保留重新选择入口 |
| system.wifi | kiosk/thinksmart-kiosk.py#wifi_connect | 切换→验证→保留或恢复 | 连接失败可回原网络 |
| system.gpu | kiosk/gpu-watchdog.py#main | 观察→异常→恢复 | 防止连续重启 |
| system.ambient | screen/idle-blanker.py#LightGate | 环境采样→滞回→暗或亮 | 阈值边缘不频繁切换 |
| system.proximity | screen/vcnl4200-proximity-daemon.py#Gate | 远→靠近→唤醒→重新布防 | 避免持续触发 |
| system.wake | screen/screen-wake-daemon.py#motion_detected | 熄屏→移动→唤醒 | 亮屏时避免多余写入 |
| system.ota | update/thinksmart-update#set_job | 下载→安装→自检→成功或回滚 | 新版本必须通过健康检查 |
| system.recovery | update/thinksmart-update#read_pending | 识别恢复记录→重试自检或继续回滚→持久化结论 | 恢复记录损坏或冲突时暂停安装，恢复未完成前保留证据 |
| system.net | net/thinksmart-net-ctl#_net_lock | 加锁→修改配置→应用→释放 | 网络设置串行执行 |
| system.airplay | airplay/thinksmart-airplay-install#allow_publishing | 安装→允许发现→检查服务 | 重试可复用已安装组件 |
| system.usb | usb/thinksmart-usb-mode#wait_role | 请求切换→等待角色→就绪或超时 | 成功后再读取挂载 |
| system.mount | usb/thinksmart-usb-mount#ACTION | 插入→挂载→拔出清理 | 分区独立处理 |
| system.microphone | xiaozhi/thinksmart-mic#PipeSource | 创建→有读者→断开回收 | 短时失去读者不立即销毁 |

## 网关

| ID | 入口 | 典型转换 | 约束和恢复 |
|---|---|---|---|
| hub.socket | connection.py#ConnectionHandler | 接入→鉴权→交互→关闭 | 每个连接独立清理 |
| hub.vad | handle/receiveAudioHandle.py#handleAudioMessage | 静音→有声→停顿→识别 | 区分空识别和超时 |
| hub.abort | handle/abortHandle.py#handleAbortMessage | 进行中→收到打断→停止 | 丢弃旧轮次音频 |
| hub.tts | handle/sendAudioHandle.py#sendAudioMessage | 首句→续句→排空→结束 | 结束前等待最后音频 |
| hub.intent | handle/intentHandler.py#client_abort | 判意图→命中或转模型→结束 | 已打断请求不再执行 |
| hub.command | agent/command_exec.py#handle | 匹配→调工具→回复或回退 | 失败不能重复执行有副作用的命令 |
| hub.clear | agent/clear_command.py#is_confirm | 请求清理→确认或取消→结束 | 只处理对应上下文 |
| hub.wake | agent/wake_arbiter.py#Round | collecting→decided→expired | 按本轮固定窗口裁决一次，候选全撤回可提前结束，迟到请求复用结果 |
| hub.sessions | agent/session_store.py#SessionStore | 选取→恢复或新建→回收 | 不跨设备或模型串会话 |
| hub.api | agent/api_agent_session.py#ApiAgentSession | 请求→流式输出→结束或取消 | 释放响应流 |
| hub.claude | agent/claude_session.py#ClaudeSession | 运行→中断→退出或恢复 | 中断确认后再复用 |
| hub.dsh | agent/dsh_session.py#DshSession | 启动→交互→退出 | 子进程结束标为不可用 |
| hub.bot | agent/grokbot_session.py#Tracker | 启动→等待→回复→完成或恢复 | 防止同一轮重复回显 |
| hub.bot-link | agent/grokbot_client.py#GrokBotError | 建连→活动→空闲释放 | 释放时取消旧计时器 |
| hub.reports | agent/reports.py#pending | 排队→静默等待→领取或过期 | 设备间隔离 |
| hub.history | agent/chat_history.py#ChatDB | 加载→追加→清理 | 中断保留实际播放部分 |
| hub.weather | agent/services.py#weather_chain | 首选→失败换源→结果 | 切源后重算有效性 |
| hub.integrations | integrations/common.py#Cache | 冷→载入→命中→过期 | 缓存按服务隔离 |
| hub.rack | integrations/rack.py#forget_session | 登录→复用→失效重登 | 配置变化失效 |
| hub.bell | integrations/doorbell.py#DoorWatch | 监听→触发→冷却→重连 | 同一次门铃去重 |
| hub.call | agent/intercom.py#Call | ringing→connecting→connected→ended | 接听后拒绝振铃超时，投递失败或取消时释放占用并通知设备 |
| hub.voice | agent/voice_clone.py#create | 上传→创建→刷新或删除 | 失败不冒充就绪 |
| hub.album | agent/album.py#upload | 接收→处理→入册或清理 | 清理未完成导入 |
| hub.photo | agent/photo_ask.py#ask_vision | 等图片→分析→结果或超时 | 只交付当前问题 |
| hub.messages | agent/msg_board.py#add | 新留言→读取→清理 | 文本和音频共同管理 |
| hub.family | agent/family.py#record | 选择成员→记录→跨日汇总 | 不同成员记录隔离 |
| hub.music | agent/nasmusic/thinksmart_qqmusic.py#_defer_save_timer | 播放→进度延迟保存→切歌 | 进度跟曲目匹配 |
| hub.smb | agent/nasmusic/thinksmart_smb_music.py#_pending_broken | 建流→读取→中断重试或关闭 | 失效连接不能复用 |
| hub.tutor | agent/tutor_host.py#ensure | 按需启动→保活→空闲回收 | 使用时不得回收 |
| hub.device-restore | agent/device_backup.py#restore_to | 指定目标→待领取→完成或取消 | 避免重复应用 |
| hub.screenshot | agent/device_health.py#take_pending | 请求→待领取→处理 | 请求一次消费 |
| hub.auth | admin/auth.py#SessionStore | 登录→有效→登出或过期 | 过期后重新鉴权 |
| hub.presence | admin/presence.py#beat | 上线→心跳→离线 | 不能把缓存当作实时状态 |
| hub.replay | admin/replay.py#project | 采集有界快照→逐小时汇总→匹配设备 | 当前心跳与历史活动分开，旧设备尾号冲突时不做归属推断 |
| hub.control | admin/device_actions.py#DeviceActions | 确认→排队→下发→设备回执→完成或未知 | 确认绑定登录会话、动作与目标实例，关机只确认离线，重启需新的开机标识 |
| hub.download | admin/model_download.py#start | 启动→下载→成功或失败 | 运行中避免重复启动 |
| hub.backup | admin/backup.py#Backups | 待机→备份→完成或失败 | 失败后释放运行锁 |
| hub.approval | admin/grokbot.py#GrokBotAdmin | 申请→等待→批准或失败 | 状态仅属于当前申请 |
| hub.update | admin/updater.py#Updater | 检查→更新→重启或失败 | 回读实际版本 |
| hub.usage | billing/store.py#UsageDB | 记录→聚合→周期切换 | 重复统计不能重复记账 |
| hub.device-tools | providers/tools/device_mcp/mcp_handler.py#MCPClient | 初始化→发现→缓存→调用 | 设备重连后重新发现 |
| hub.tool-list | providers/tools/device_mcp/mcp_client.py#_cached_available_tools | 空→生成→失效 | 能力变化刷新 |
| hub.endpoint | providers/tools/mcp_endpoint/mcp_endpoint_client.py#websocket | 建连→发现→断开 | 断开清旧工具 |
| hub.tool-worker | providers/tools/server_mcp/mcp_client.py#_worker_task | 启动→工作→退出 | 关闭释放任务 |
| hub.tool-executor | providers/tools/server_mcp/mcp_executor.py#_initialized | 初始化→就绪→释放 | 未就绪避免调用 |
| hub.tool-init | providers/tools/unified_tool_handler.py#finish_init | 注册→就绪→处理请求 | 初始化完成前保护调用 |
| hub.tool-cache | providers/tools/unified_tool_manager.py#_cached_tools | 建表→命中→失效 | 工具和描述同步更新 |
| hub.tool-stream | utils/tool_markup.py#_in_call | 文字→工具片段→恢复文字 | 跨包保留未完成标记 |
| hub.rate | utils/audioRateController.py#start_timestamp | 首帧→限速发送→重置 | 新轮重新计时 |
| hub.gc | utils/gc_manager.py#_task | 启动→周期回收→停止 | 避免重复后台任务 |
| hub.voiceprint | utils/voiceprint_provider.py#enabled | 配置→启用或降级→识别 | 不可用时不冒认身份 |
| hub.asr-auth | providers/asr/aliyun.py#expire_time | 获取→复用→过期 | 过期后刷新 |
| hub.asr-ali | providers/asr/aliyun_stream.py#ASRProvider | 握手→就绪→转发→结束 | 释放转发任务 |
| hub.asr-bailian | providers/asr/aliyunbl_stream.py#ASRProvider | 建连→任务→识别→结束 | 结果匹配本次任务 |
| hub.asr-doubao | providers/asr/doubao_stream.py#ASRProvider | 建连→处理→停止 | 停止阶段不重入 |
| hub.asr-xf | providers/asr/xunfei_stream.py#ASRProvider | 建连→就绪→识别→关闭 | 清除旧文本 |
| hub.tts-auth | providers/tts/aliyun.py#expire_time | 获取→复用→过期 | 过期后刷新 |
| hub.tts-buffer | providers/tts/base.py#tts_stop_request | 首句→缓冲→排空或取消 | 取消不继续出声 |
| hub.tts-ali | providers/tts/aliyun_stream.py#TTSProvider | 建连→合成→空闲→释放 | 结束监控任务 |
| hub.tts-bailian | providers/tts/alibl_stream.py#TTSProvider | 建连→会话→空闲回收 | 区分连接与会话 |
| hub.tts-huoshan | providers/tts/huoshan_double_stream.py#TTSProvider | 建连→双向流→关闭 | 不发送过期会话内容 |
| hub.tts-xf | providers/tts/xunfei_stream.py#TTSProvider | 激活→合成→释放 | 在活动阶段保留连接 |
| hub.cli | providers/llm/claude_cli/claude_cli.py#_retiring | 运行→分离或取消→回收 | 已回收进程不可复用 |
| hub.mem0 | providers/memory/mem0ai/mem0ai.py#use_mem0 | 配置→可用或禁用 | 不可用时降级 |
| hub.powermem | providers/memory/powermem/powermem.py#use_powermem | 配置→可用或禁用 | 不可用时降级 |
| hub.hello | handle/textHandler/helloMessageHandler.py#HelloTextMessageHandler | 握手→协商→就绪 | 能力属于当前连接 |
| hub.listen | handle/textHandler/listenMessageHandler.py#ListenTextMessageHandler | 开始→监听→停止 | 区分按住说与自动判停 |
| hub.greeting | agent/greetings.py#decide | 选择→发出→记录 | 频率受最近记录约束 |
| hub.proxy | integrations/webproxy.py#handle | 代理→会话过期→重登或失败 | 限制重试次数 |
| hub.bot-report | agent/grokbot_session.py#AfterWatch | 延迟任务→观察→回报或停止 | 避免重复交付已答内容 |

## 网关后台与手机页

| ID | 入口 | 典型转换 | 约束和恢复 |
|---|---|---|---|
| admin.session | ui/navigation.js#expired | 登录→有效→超时→重新登录 | 未登录不响应业务快捷键 |
| admin.navigation | ui/navigation.js#dirty | 浏览→编辑→保存或确认放弃 | 搜索跳转同样检查未保存修改 |
| admin.layout | ui/layout.js#openDrawer | 展开→抽屉→关闭 | 窄屏保持可返回入口 |
| admin.agents | ui/agents.js#agentEdit | 列表→编辑→保存或取消 | 防止表单串项 |
| admin.billing | ui/billing.js#costTab | 时间范围→请求→显示 | 结果对应当前筛选 |
| admin.devices | ui/fleet.js#renderDeviceSettings | 搜索筛选→选中设备→查看健康或回看 | 设备切换不能带入前一台的操作结果，页面切换后停止刷新 |
| admin.services | ui/devices.js#renderServices | 未测→检查单项或整组→通过、失败或跳过 | 未配置和关闭的服务不记作连接失败，单项可重试 |
| admin.power | ui/fleet.js#confirmPower | 准备确认→取消、超时或提交→等待回应 | 设备名和标识同时可见，按取消或切换页面不提交 |
| admin.family | ui/family.js#askDeleteDevice | 选择→确认→移除或保留 | 取消不改变设备 |
| admin.commands | ui/intent.js#renderCommands | 选择→修改→保存 | 切设备保护未提交修改 |
| admin.maintenance | ui/maintenance.js#renderUpdate | 检查→更新→等待重连 | 退出页面清理刷新 |
| admin.media | ui/media.js#renderMedia | 配置来源→验证→加载 | 来源变化不复用旧结果 |
| admin.models | ui/models.js#visionDirty | 选择→修改→提交或丢弃 | 不覆盖其他服务配置 |
| admin.names | ui/names.js#renderCallNames | 编辑→提交→回读 | 保存完成才清修改标志 |
| admin.speech | ui/speech.js#saveAndReload | 修改→保存→重载 | 保存失败保留编辑状态 |
| admin.health | ui/status.js#statusExtra | 进入→采集→切走 | 离页停止刷新 |
| admin.replay | ui/replay.js#renderReplay | 载入快照→选时段或设备→查看阶段→回到全部 | 刷新失败保留上次结果，离开页面丢弃迟到响应 |
| admin.call | call.html#finish | 选设备→授权→呼叫→挂断 | 结束释放媒体流 |
| admin.message | msg.html#recStart | 录音→停止→发送或放弃 | 发送中避免双击 |
| admin.photo | photo.html#sendMany | 选择→压缩→发送→查询结果 | 过期请求不得覆盖新选择 |
| admin.lists | lists.html#flush | 本地修改→排队→同步或失败 | 待同步项保留重试路径 |

## 讲题

| ID | 入口 | 典型转换 | 约束和恢复 |
|---|---|---|---|
| tutor.session | thinksmart-tutor.py#TutorEngine | 取题→处理→讲解→下一题或结束 | 清除上一题上下文 |
| tutor.camera | thinksmart-tutor.py#UVCCameraManager | 探测→取景→冻结→释放 | 结束后归还摄像头 |
| tutor.mobile | thinksmart-tutor.py#PhoneStudioManager | 配对→连接→传图→断开 | 旧连接不能覆盖新输入 |
| tutor.voice | thinksmart-tutor.py#TutorVoiceRecorder | 待机→录制→结束或取消 | 停止后释放资源 |
| tutor.cowrite | thinksmart-tutor.py#CoWriteMonitor | 监听→变化→反馈→停止 | 只反馈当前题 |
| tutor.dictation | thinksmart-tutor.py#DictationManager | 选内容→逐项听写→结束 | 取消后不推进下一项 |
| tutor.preview | web/index.html#frozen | 取景→冻结→裁剪或重拍 | 重拍清除上次选区 |
| tutor.phone | web/mobile.html#disabled | 选图→提交→恢复 | 请求完成恢复按钮 |
