"""机身摄像头（camera.py）：拆 MJPEG 流里的帧；不同屏幕方向把画面转正的滤镜。"""
from thinksmart_client import camera


def test_split_jpegs_keeps_the_partial_tail():
    a, b = b'\xff\xd8AAA\xff\xd9', b'\xff\xd8BB\xff\xd9'
    frames, rest = camera.split_jpegs(b'junk' + a + b + b'\xff\xd8CC')
    assert frames == [a, b] and rest == b'\xff\xd8CC'
    frames, rest = camera.split_jpegs(rest + b'C\xff\xd9')
    assert frames == [b'\xff\xd8CCC\xff\xd9'] and rest == b''


def test_rotation_filters():
    graph = lambda r: camera.ffmpeg_args(r)[camera.ffmpeg_args(r).index('-filter_complex') + 1]
    assert graph('90') == '[0:v]fps=8,split=2[p][s];[p]scale=640:360,hflip[pv];[s]fps=2[st]'   # 横屏：本来就是正的
    assert graph('normal') == '[0:v]fps=8,split=2[p][s];[p]scale=640:360,transpose=1,hflip[pv];[s]fps=2,transpose=1[st]'
    assert ',transpose=2,' in graph('180') and ',hflip,vflip,hflip[pv]' in graph('270')
    assert '-use_wallclock_as_timestamps' in camera.ffmpeg_args('normal')   # 不然 fps 滤镜补帧补到占满 4 个核


def test_preview_waits_for_the_first_frame(monkeypatch):
    """摄像头刚打开、第一帧还没出来时，预览要等它，不能马上结束（曾经一连上就断开）。"""
    import asyncio
    from types import SimpleNamespace

    async def run():
        cam = camera.Camera(lambda: 'normal')
        cam.seq = 41                                     # 上一次打开留下的计数
        proc = SimpleNamespace(returncode=None, terminate=lambda: None)

        async def start():
            cam.proc = proc
        monkeypatch.setattr(cam, '_start', start)
        gen = cam.frames()
        first = asyncio.create_task(gen.__anext__())
        await asyncio.sleep(0.05)
        assert not first.done()                          # 还没有画面：在等
        async with cam.changed:
            cam.frame, cam.seq = b'\xff\xd8x\xff\xd9', cam.seq + 1
            cam.changed.notify_all()
        assert await asyncio.wait_for(first, 1) == b'\xff\xd8x\xff\xd9'
        await gen.aclose()
        assert cam.users == 0
    asyncio.run(run())


def test_preview_releases_the_camera_when_closed(monkeypatch):
    """页面断开时关掉生成器，摄像头的使用计数要回到 0（之前漏了，ffmpeg 开了几个小时）。"""
    import asyncio
    from types import SimpleNamespace

    async def run():
        cam = camera.Camera(lambda: 'normal')
        proc = SimpleNamespace(returncode=None, terminate=lambda: None)

        async def start():
            cam.proc = proc
        monkeypatch.setattr(cam, '_start', start)
        cam.frame, cam.seq = b'\xff\xd8x\xff\xd9', 5
        gen = cam.frames()
        assert await gen.__anext__() == b'\xff\xd8x\xff\xd9' and cam.users == 1
        await gen.aclose()
        assert cam.users == 0
    asyncio.run(run())


def test_bridge_starts_on_use_and_stops_a_while_after(monkeypatch):
    """摄像头桥用时才开：第一个用的把它开起来，第二个不重开；都用完 BRIDGE_IDLE 秒后关。"""
    import asyncio
    calls, state = [], {'active': False}

    async def fake(*args):
        calls.append(args)
        if args[:2] == ('systemctl', 'is-active'):
            return 0, 'active' if state['active'] else 'inactive'
        if 'start' in args:
            state['active'] = True
        if 'stop' in args:
            state['active'] = False
        return 0, ''
    monkeypatch.setattr(camera, '_systemctl', fake)
    monkeypatch.setattr(camera, 'BRIDGE_WARM', 0)
    monkeypatch.setattr(camera, '_bridge', {'users': 0, 'stopper': None, 'lock': None})

    async def run():
        await camera.bridge_hold()
        await camera.bridge_hold()
        assert sum('start' in c for c in calls) == 1
        camera.bridge_release(0.05)
        await asyncio.sleep(0.1)
        assert state['active']                       # 还有一个在用
        camera.bridge_release(0.05)
        await asyncio.sleep(0.1)
        assert not state['active']
    asyncio.run(run())


def test_concurrent_preview_and_shoot_start_only_one_reader(tmp_path, monkeypatch):
    import asyncio
    from types import SimpleNamespace

    async def run():
        cam = camera.Camera(lambda: 'normal')
        entered, release, stopped = asyncio.Event(), asyncio.Event(), asyncio.Event()
        starts = []

        async def hold():
            entered.set()
            await release.wait()

        async def start(*args, **kwargs):
            starts.append(args)
            return SimpleNamespace(pid=1, returncode=None, terminate=stopped.set)

        async def read(proc):
            await stopped.wait()

        monkeypatch.setattr(camera, 'STILL', tmp_path / 'still.jpg')
        monkeypatch.setattr(camera, 'IDLE_STOP', 0)
        monkeypatch.setattr(camera, 'bridge_hold', hold)
        monkeypatch.setattr(camera, 'bridge_release', lambda: None)
        monkeypatch.setattr(camera.asyncio, 'create_subprocess_exec', start)
        monkeypatch.setattr(cam, '_read', read)
        first = asyncio.create_task(cam.acquire())
        await asyncio.wait_for(entered.wait(), 1)
        second = asyncio.create_task(cam.acquire())
        await asyncio.sleep(0)
        assert cam.users == 2 and cam.phase == 'starting'
        release.set()
        await asyncio.gather(first, second)
        assert len(starts) == 1 and cam.phase == 'running'
        cam.release()
        cam.release()
        assert cam.phase == 'cooling'
        await cam.acquire()
        assert not stopped.is_set() and len(starts) == 1
        cam.release()
        await asyncio.wait_for(stopped.wait(), 1)
        assert cam.phase == 'stopping' and not cam.bridge_held
    asyncio.run(run())


def test_cancelled_start_and_waiter_do_not_leak_camera_users(monkeypatch, tmp_path):
    import asyncio

    async def run():
        entered = asyncio.Event()
        cam = camera.Camera(lambda: 'normal')
        bridge = {'users': 0, 'stopper': None, 'lock': None}
        monkeypatch.setattr(camera, '_bridge', bridge)
        monkeypatch.setattr(camera, 'STILL', tmp_path / 'still.jpg')

        async def block(*args):
            entered.set()
            await asyncio.Event().wait()

        monkeypatch.setattr(camera, '_systemctl', block)
        first = asyncio.create_task(cam.acquire())
        await asyncio.wait_for(entered.wait(), 1)
        waiting = asyncio.create_task(cam.acquire())
        await asyncio.sleep(0)
        waiting.cancel()
        await asyncio.gather(waiting, return_exceptions=True)
        assert cam.users == 1 and cam.phase == 'starting'
        first.cancel()
        await asyncio.gather(first, return_exceptions=True)
        assert cam.users == bridge['users'] == 0 and cam.phase == 'idle'
    asyncio.run(run())


def test_reacquire_during_bridge_shutdown_waits_for_restart(monkeypatch):
    import asyncio

    async def run():
        stopping, resume = asyncio.Event(), asyncio.Event()
        active = [True]
        bridge = {'users': 0, 'stopper': None, 'lock': None}

        async def systemctl(*args):
            if 'stop' in args:
                stopping.set()
                await resume.wait()
                active[0] = False
            if 'start' in args:
                active[0] = True
            return 0, 'active' if active[0] else 'inactive'

        monkeypatch.setattr(camera, '_bridge', bridge)
        monkeypatch.setattr(camera, '_systemctl', systemctl)
        monkeypatch.setattr(camera, 'BRIDGE_WARM', 0)
        await camera.bridge_hold()
        camera.bridge_release(0)
        await asyncio.wait_for(stopping.wait(), 1)
        opening = asyncio.create_task(camera.bridge_hold())
        await asyncio.sleep(0)
        assert not opening.done()
        resume.set()
        await asyncio.wait_for(opening, 1)
        assert active[0] and bridge['users'] == 1
        camera.bridge_release()
    asyncio.run(run())
