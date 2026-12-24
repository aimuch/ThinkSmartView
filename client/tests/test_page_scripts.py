"""The page's scripts load together: web/v2/index.html's classic scripts share one global scope, so a
top-level name declared in two of them makes the later file fail to load as a whole (home.js once
redeclared app.js's KIND_ICON and the 家居 page, content cards and rotation all went dead).

Needs node; skipped without it. Run like test_barge_in.py.
"""
import pathlib
import re
import shutil
import subprocess

import pytest

V2 = pathlib.Path(__file__).resolve().parent.parent / 'web' / 'v2'


def page_scripts():
    html = (V2 / 'index.html').read_text()
    return [V2 / src.split('/static/v2/', 1)[1] for src in re.findall(r'<script src="([^"]+)"', html)
            if '/vendor/' not in src]


@pytest.mark.skipif(not shutil.which('node'), reason='node not installed')
def test_scripts_parse_together(tmp_path):
    files = page_scripts()
    assert [f.name for f in files] == ['saver.js', 'app.js', 'device-settings.js', 'media.js', 'appearance.js',
                                        'camera.js', 'schedule.js', 'network.js', 'settings.js', 'demo.js',
                                        'home.js', 'work.js', 'pack.js', 'wf.js',
                                        'find-settings.js', 'agenda.js', 'dash.js', 'screen.js']
    both = tmp_path / 'page.js'
    both.write_text('\n;\n'.join(f.read_text() for f in files))
    r = subprocess.run(['node', '--check', str(both)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


def test_every_colour_variable_used_has_a_default():
    """深色主题没有 --track 时，关着的开关只剩一个白点（设计画布第 85 块 ①）：var(--x) 不带默认值的，
    tokens.css 的 :root 里都要有。"""
    root = (V2 / 'tokens.css').read_text()
    defined = set(re.findall(r'(--[\w-]+)\s*:', root))
    for css in ('app.css', 'looks.css'):
        text = re.sub(r'/\*.*?\*/', '', (V2 / css).read_text(), flags=re.S)
        defined |= set(re.findall(r'(--[\w-]+)\s*:', text.split('body[data-theme')[0]))
    for css in sorted(V2.glob('*.css')):
        text = re.sub(r'/\*.*?\*/', '', css.read_text(), flags=re.S)
        for name in ('--track', '--card', '--card2', '--line', '--ink', '--ink2', '--ink3', '--accent'):
            if re.search(r'var\(' + name + r'\)', text):
                assert name in defined, f'{css.name} 用了 var({name})，tokens.css 里没有默认值'


def test_stylesheets_have_balanced_braces():
    """少一个 } 后面的规则就全进了上一个 @media（0.1.715：删旧样式时把 `@media (orientation: portrait) { … }`
    删掉了一半，后面的样式在横屏全都不生效）。"""
    for css in sorted(V2.glob('*.css')):
        text = re.sub(r'/\*.*?\*/', '', css.read_text(), flags=re.S)
        depth = 0
        for n, line in enumerate(text.splitlines(), 1):
            depth += line.count('{') - line.count('}')
            assert depth >= 0, f'{css.name}:{n} 多了一个 }}'
        assert depth == 0, f'{css.name}: 少了 {depth} 个 }}'


def test_hidden_layers_stay_hidden():
    """待机页的钟面层（saver.css）写了 display:flex，没有 [hidden] 那条时，不用钟面也是一块黑底盖住时钟和照片（2026-12-11 书房）。"""
    css = (V2 / 'saver.css').read_text()
    assert '#sbFace[hidden]{display:none!important}' in css


def test_element_ids_are_unique():
    """同一个 id 写了两次时，后加的卡片会把原来那张的内容抢走（2026-12-11：「后台服务」和「接入的服务」都叫 svcList）。"""
    html = (V2 / 'index.html').read_text()
    ids = re.findall(r'\sid="([^"]+)"', html)
    dup = sorted({i for i in ids if ids.count(i) > 1})
    assert not dup, dup


def test_hidden_always_hides():
    """写了 hidden 就一定藏：带 display 的样式会盖掉浏览器自带的 [hidden]（「锁住」按钮、纯黑屏保都出过这个错）。"""
    css = (V2 / 'app.css').read_text()
    assert '[hidden] { display: none !important; }' in css


def test_full_screen_layers_do_not_fade_or_slide():
    """盖满整屏的层一帧出现、一帧消失（2026-12-13）：屏幕网页是 CPU 画的，开头几帧一帧 130 多毫秒，整屏淡入会画出一帧
    半透明（两页叠在一起，像「闪一下」），滑动只画出两三下（像「晃一下」）。工作台、设置都犯过。只有慢慢变的氛围
    （温柔叫醒的光、背景光晕）不算。"""
    import re
    ambient = {'.gentle-glow', 'body::before', 'body.identify::after'}
    bad = []
    for name in ('app.css', 'looks.css'):
        css = re.sub(r'/\*.*?\*/', '', (V2 / name).read_text(), flags=re.S)
        for sel, body in re.findall(r'([^{}]+)\{([^{}]*)\}', css):
            sel = ' '.join(sel.split())
            full = 'position: fixed' in body and re.search(r'inset:\s*0\b', body)
            if (full or sel.startswith('.sheet')) and sel not in ambient and re.search(r'\b(transition|animation)\s*:', body):
                bad.append(f'{name}: {sel}')
    assert not bad, bad


def test_no_scaling_on_press():
    """按下时不缩放、不用 :active（2026-12-13）：WebKitGTK 抬手后补来的鼠标「按下」落在手指下面刚换上来的按钮上
    （点开设置后正好是右上角的 ✕），让它缩一下、弹回、再缩一下＝「点开时晃一下」。按下的样式写在 .pressing 上。"""
    import re
    bad = []
    for name in ('app.css', 'looks.css'):
        css = re.sub(r'/\*.*?\*/', '', (V2 / name).read_text(), flags=re.S)
        for sel, body in re.findall(r'([^{}]+)\{([^{}]*)\}', css):
            if ':active' in sel and ('transform' in body or '.wk-grip' not in sel):
                bad.append(f"{name}: {' '.join(sel.split())}")
    assert not bad, bad


def test_calm_names_every_endless_animation():
    """开面板、换页签都会开关 body.calm：写成 `.app *` 时几百个节点全部重算（2026-12-24 真机一次 55 毫秒），所以只点名
    会一直动的那几样。新加一直动的动画：在首页和仪表盘里的写进 body.calm 那条，别处的写进这里的 elsewhere。"""
    calm, endless = '', []
    for name in ('app.css', 'looks.css'):
        css = re.sub(r'/\*.*?\*/', '', (V2 / name).read_text(), flags=re.S)
        for sel, body in re.findall(r'([^{}]+)\{([^{}]*)\}', css):
            if 'body.calm' in sel:
                calm += sel
            if re.search(r'\banimation:[^;]*\binfinite\b', body):
                endless += [' '.join(x.split()) for x in sel.split(',')]
    assert '*' not in calm and len(endless) > 15
    # 设置、WiFi、扫码、来电、响铃、照片、AirPlay 这些单独的层
    elsewhere = ('.upd-bar', '.slide-dot', '.ring-bell', '.close.spin', '.w-spin', 'body.identify', '.call-av', '.ap-', '.photo-scan')
    named = re.findall(r'\.[\w-]+', calm.split(':is(')[1])
    bad = [s for s in endless if not any(n in s for n in named) and not any(e in s for e in elsewhere)]
    assert not bad, bad


def test_closed_sheets_do_not_restyle_their_contents():
    """藏全屏层不用 opacity / visibility / pointer-events：这几样会传给里面每个节点（设置里一千多个）。"""
    css = re.sub(r'/\*.*?\*/', '', (V2 / 'app.css').read_text(), flags=re.S)
    rules = [b for s, b in re.findall(r'([^{}]+)\{([^{}]*)\}', css) if s.strip() in ('.sheet', '.sheet.on')]
    assert len(rules) >= 2 and not any(re.search(r'opacity|visibility|pointer-events', b) for b in rules)
