import sys, os, shutil
U=os.environ.get('FUBIN_DEVICE', '../thinksmart-view/device') + '/home/web'   # 上游克隆的 device/home/web
O=sys.argv[1]
os.makedirs(O, exist_ok=True)
h=open(U+'/index.html').read().split('\n')
def L(a,b): return '\n'.join(h[a-1:b])
def must(t, a, b):
    assert t.count(a) == 1, '上游这里变了，脚本要跟着改：' + a[:60]
    return t.replace(a, b, 1)
js=[]
js.append("""'use strict';
/* 工具箱（科学计算、英语词典、课程表、汇率换算、世界时钟）。页面和代码来自 fubin0478/thinksmart-view（GPL-3.0，
   device/home/web/index.html 的工具页和计算器、study_tools.js），后端是客户端的 toolbox.py。
   放在小麦主页上的全屏框里：「主页」按钮请外层关掉这一层（postMessage {tools: 'close'}）。 */
const $ = id => document.getElementById(id);
const visible = true;
const pluginOn = () => true;
const tpOpen = () => false;   // 上游的专注页：这里没有
const enabledToolTabs = () => ['calc', 'dict', 'sched', 'fx', 'worldclock', 'tide', 'meds', 'cd'];
let sunTimes = null;   // 世界时钟「本地」那张用；这里没有主页的日出日落，按城市自己算
const etagCache = new Map();
function post(msg) { try { parent.postMessage(Object.assign({ tools: true }, msg), '*'); } catch (e) {} }
""")
for a,b in ((3111,3116),(3158,3158),(3168,3191),(4302,4302),(3500,3524),(4006,4022)):   # 4006：顶栏滚到当前页签（v1.2.2）
    js.append(L(a,b))
js.append(L(4175,4182))
js.append(must(L(4183,4218),
  "    if (typeof window.renderStudyTools === 'function') window.renderStudyTools(t);",
  "    if (typeof window.renderStudyTools === 'function') window.renderStudyTools(t);\n"
  "    if (t === 'meds' && window.renderMeds) window.renderMeds(); else if (window.stopMeds) window.stopMeds();   // 吃药提醒（meds.js）"))
js.append("""function openToolPage(tab = 'calc') {
  const p = $('toolPage');
  if (!p) return;
  if (!p.classList.contains('show')) { p.classList.add('show'); p.setAttribute('aria-hidden', 'false'); document.body.classList.add('tl-open'); }
  setToolTab(tab);
}
function closeToolPage() {
  const aud = $('tlDictAudio');
  if (aud && !aud.paused) { try { aud.pause(); } catch (e) {} }
  if (typeof window.stopStudyTools === 'function') window.stopStudyTools();
  if (typeof window.resetWorldClockPreview === 'function') window.resetWorldClockPreview();
  calcState.portTapeOpen = false;
  post({ cmd: 'close' });
}""")
js.append(L(5051,5081))
js.append(L(6338,7052))
js.append(L(6305,6337))
js.append("""
// 在这里点着也算有人在用：告诉外层（不然待机页会在用着的时候盖上来），最多 2 秒一次
let lastTouchPost = 0;
document.addEventListener('pointerdown', () => { const n = Date.now(); if (n - lastTouchPost > 2000) { lastTouchPost = n; post({ cmd: 'touch' }); } }, { capture: true, passive: true });
// 时钟
function tickClock() { const d = new Date(); setText($('tlClock'), String(d.getHours()).padStart(2, '0') + ':' + String(d.getMinutes()).padStart(2, '0')); }
tickClock(); setInterval(tickClock, 5000);
// 外层：打开哪一页（?tab= 或 postMessage {tools: 'open', tab}）；外层收起时停掉声音和定时器
window.addEventListener('message', e => {
  const d = e.data || {};
  if (d.tools === 'open') openToolPage(d.tab || lastToolTab());
  if (d.tools === 'hide') { if (typeof window.stopStudyTools === 'function') window.stopStudyTools(); const a = $('tlDictAudio'); if (a && !a.paused) a.pause(); }
  if (d.tools === 'show' && typeof window.resumeStudyTools === 'function') window.resumeStudyTools();
  if (d.theme) { document.documentElement.setAttribute('data-theme', d.theme === 'light' ? 'light' : 'dark'); if (typeof window.syncWorldClockTheme === 'function') window.syncWorldClockTheme(); }
  if (d.vars && typeof d.vars === 'object') {   // 小麦皮肤（skin.css）：主页当前主题的颜色
    for (const [k, v] of Object.entries(d.vars)) if (/^[a-z0-9-]+$/.test(k) && typeof v === 'string' && v.length < 200) document.documentElement.style.setProperty('--x-' + k, v);
    document.documentElement.classList.add('xm');
  }
});
""")
boot="""<script>
openToolPage(new URLSearchParams(location.search).get('tab') || lastToolTab());
</script>"""
style='\n'.join(h[8:2191]).replace('<link rel="stylesheet" href="/study_tools.css">', '<link rel="stylesheet" href="study_tools.css">')
dom=(L(2597,2609) + '\n' + L(2992,3045))   # 天气图标的渐变（WI 里的 url(#wg-…)）+ 工具页
# 我们加的一页：吃药提醒（meds.js，后端是上游的 /api/home/checkins）
dom=must(dom, '<button class="tp-md" data-tl="tide" role="tab" aria-selected="false" type="button">潮汐</button>',
  '<button class="tp-md" data-tl="tide" role="tab" aria-selected="false" type="button">潮汐</button>\n        <button class="tp-md" data-tl="meds" role="tab" aria-selected="false" type="button">吃药提醒</button>')
dom=must(dom, '<div class="tl-pane" id="tlTidePane" aria-label="全国沿海潮汐预报"></div>',
  '<div class="tl-pane" id="tlTidePane" aria-label="全国沿海潮汐预报"></div>\n      <div class="tl-pane md-pane" id="tlMedPane" aria-label="吃药提醒"></div>')
assert 'tlMedPane' in dom and 'data-tl="meds"' in dom
page=f"""<!doctype html>
<html lang="zh-CN" data-theme="dark">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>工具箱</title>
<script>try{{var t=new URLSearchParams(location.search).get('theme');if(t==='light')document.documentElement.setAttribute('data-theme','light')}}catch(e){{}}</script>
{style}
<style>
/* 在小麦的全屏框里：工具页一直显示，铺满 */
html, body {{ margin: 0; height: 100%; overflow: hidden; }}
#toolPage {{ display: block; }}
</style>
</head>
<body class="tl-open">
{dom}
<script>
{chr(10).join(js)}
</script>
<script src="study_tools.js"></script>
<script src="meds.js"></script>
<link rel="stylesheet" href="meds.css">
{boot}
</body>
</html>
"""
open(O+'/index.html','w').write(page)
for f in ('study_tools.js','study_tools.css','study_data.json'):
    shutil.copy(U+'/'+f, O+'/'+f)
# 潮汐：这里的工具箱没地方填和风天气的 Key，提示里不说「配置和风天气后…」（两处）
t = open(O + '/study_tools.js').read()
old = "'离线天文推算仅供参考；配置和风天气后将自动切换为站点实测潮汐与沿海气象'"
assert t.count(old) == 2, '上游潮汐的提示变了'
t = t.replace(old, "'按天文规律推算的潮时，仅供参考；各地海湾可能差几个小时'")
open(O + '/study_tools.js', 'w').write(t)
if os.path.isdir(O+'/ipa'): shutil.rmtree(O+'/ipa')
shutil.copytree(U+'/ipa', O+'/ipa')


# 我们加的「倒数日」一页（countdowns.js，后端是上游的 CountdownStore）
t = open(O + '/index.html').read()
for a, b in (
    ('type="button">吃药提醒</button>', 'type="button">吃药提醒</button>\n        <button class="tp-md" data-tl="cd" role="tab" aria-selected="false" type="button">倒数日</button>'),
    ('aria-label="吃药提醒"></div>', 'aria-label="吃药提醒"></div>\n      <div class="tl-pane md-pane" id="tlCdPane" aria-label="倒数日"></div>'),
    ("window.stopMeds();   // 吃药提醒（meds.js）", "window.stopMeds();   // 吃药提醒（meds.js）\n    if (t === 'cd' && window.renderCountdowns) window.renderCountdowns();   // 倒数日（countdowns.js）"),
    ('<script src="meds.js"></script>', '<script src="meds.js"></script>\n<script src="countdowns.js"></script>'),
    ('<link rel="stylesheet" href="meds.css">', '<link rel="stylesheet" href="meds.css">\n<link rel="stylesheet" href="skin.css">'),
):
    assert a in t, a
    t = t.replace(a, b, 1)
open(O + '/index.html', 'w').write(t)
