import pytest

from core.admin.device_actions import DeviceActions
from .test_admin import cfg_path, client  # noqa: F401

CAP = dict(instance='abc', boot='boot-1')


async def test_control_auth_and_delivery(client):
    endpoint = '/admin/api/device-actions'
    assert (await client.get(endpoint)).status == 401
    assert (await client.post(endpoint, json={})).status == 401
    await client.post('/admin/api/setup', json={'password': 'pass-1234'})
    body = dict(device='a', action='reboot')
    assert (await client.post(endpoint, json=body, headers={'Origin': 'https://other.invalid'})).status == 403
    assert (await client.post(endpoint, data='{}')).status == 415
    assert (await client.post(endpoint, json=body)).status == 409
    beat = dict(device='a', control=CAP)
    assert not (await (await client.post('/kiosk/reports', json=beat)).json())['control']
    ticket = await (await client.post(endpoint, json=dict(**body, prepare=True))).json()
    assert (await client.post(endpoint, json={**body, 'token': ticket['token']})).status == 200
    assert (await client.post(endpoint, json={**body, 'token': ticket['token']})).status == 409
    cmd = (await (await client.post('/kiosk/reports', json=beat)).json())['control']
    assert cmd['action'] == 'reboot' and cmd['device'] == 'a'
    assert not (await (await client.post('/kiosk/reports', json=beat)).json())['control']
    ack = dict(**cmd, state='accepted')
    url = '/kiosk/device-action'
    assert (await client.post(url, json=ack, headers={'Forwarded': 'for=local'})).status == 403
    assert (await client.post(url, json=ack)).status == 200
    await client.post('/kiosk/reports', json=dict(device='a', control=dict(instance='new', boot='boot-2')))
    item = next(r for r in (await (await client.get(endpoint)).json())['devices'] if r['device_id'] == 'a')
    assert item['job']['state'] == 'done' and 'instance' not in item and 'id' not in item['job']
    assert item['restarted'] > 0


@pytest.fixture
def manager():
    clock = [100]
    m = DeviceActions(lambda: clock[0])
    m.heartbeat('a', CAP)
    m.heartbeat('b', CAP)
    return m, clock


def test_confirm_is_single_use_and_scoped(manager):
    m, clock = manager
    t = m.request('a', 'shutdown', 'login', prepare=True)['token']
    for d, a, s in [('a', 'shutdown', 'other'), ('b', 'shutdown', 'login'), ('a', 'reboot', 'login'),
                    ('a', 'exec', 'login')]:
        with pytest.raises(ValueError):
            m.request(d, a, s, token=t)
    m.request('a', 'shutdown', 'login', token=t)
    assert m.heartbeat('b', CAP) is None
    cmd = m.heartbeat('a', CAP)
    assert not m.acknowledge('a', {**cmd, 'id': 'wrong', 'state': 'accepted'})
    assert m.acknowledge('a', dict(**cmd, state='accepted'))
    assert m.acknowledge('a', dict(**cmd, state='failed'))
    assert not m.acknowledge('a', dict(**cmd, state='accepted'))
    with pytest.raises(ValueError):
        m.request('a', 'shutdown', 'login', token=t)


def test_health_cutoff_follows_boot_not_client_restart(manager):
    m, _ = manager
    m.heartbeat('a', dict(instance='other', boot='boot-1'))
    assert m.view('a')['restarted'] == 0
    m.heartbeat('a', dict(instance='new', boot='boot-2'))
    cutoff = m.view('a')['restarted']
    m.heartbeat('a', dict(instance='new', boot='boot-2'))
    assert m.view('a')['restarted'] == cutoff > 0
    assert not m.view('b')['restarted']


def test_expiry_legacy_and_restart(manager):
    m, clock = manager
    token = m.request('a', 'reboot', 'login', prepare=True)['token']
    clock[0] += 26
    with pytest.raises(ValueError):
        m.request('a', 'reboot', 'login', token=token)
    m.request('a', 'locate', 'login')
    assert not m.heartbeat('a', dict(instance='new', boot='boot-1'))
    assert m.view('a')['job']['state'] == 'expired'
    assert not m.heartbeat('a', None)
    with pytest.raises(ValueError):
        m.request('a', 'locate', 'login')
    m.request('b', 'check', 'login')
    clock[0] += 23
    assert not m.heartbeat('b', CAP)
    assert m.view('b')['job']['state'] == 'expired'


def test_reboot_needs_new_boot_id_and_offline_is_not_proof(manager):
    m, clock = manager
    for device, action in [('a', 'shutdown'), ('b', 'reboot')]:
        t = m.request(device, action, 'login', prepare=True)['token']
        m.request(device, action, 'login', token=t)
        cmd = m.heartbeat(device, CAP)
        assert m.acknowledge(device, dict(**cmd, state='accepted'))
    clock[0] += 47
    assert m.view('a')['job']['state'] == 'offline'
    assert m.view('b')['job']['state'] == 'accepted'
    assert not m.heartbeat('b', dict(instance='new', boot='boot-1'))
    assert m.view('b')['job']['state'] != 'done'


IDLE = dict(state='done', version='0.1.744', message='已更新到 0.1.744', progress=None, time=1)
OFFER = dict(client='0.1.745', system='0.2.34', job=IDLE)


def installing(m, update=OFFER):
    m.heartbeat('a', CAP, update)
    token = m.request('a', 'install', 'login', prepare=True)['token']
    m.request('a', 'install', 'login', token=token)
    return m.heartbeat('a', CAP, update)


def test_install_follows_the_updater_across_restarts(manager):
    m, _ = manager
    cmd = installing(m)
    assert (cmd['client'], cmd['system']) == ('0.1.745', '0.2.34')
    assert not m.acknowledge('a', dict(**cmd, state='done'))
    assert m.acknowledge('a', dict(**cmd, state='accepted'))
    m.heartbeat('a', CAP, OFFER)                                    # 上一次更新的结果，不能当成这一次的
    assert m.view('a')['job']['state'] == 'accepted'
    m.heartbeat('a', CAP, {**OFFER, 'job': dict(state='downloading', message='正在下载', progress=.4, time=2)})
    assert m.view('a')['job']['message'] == '正在下载 40%'
    m.heartbeat('a', dict(instance='new', boot='boot-1'),           # 系统层先装完，客户端还没装
                dict(client='0.1.745', system='', job=dict(state='done', version='0.2.34', time=3)))
    assert m.view('a')['job']['state'] == 'accepted'
    m.heartbeat('a', dict(instance='newer', boot='boot-2'),
                dict(client='', system='', job=dict(state='done', version='0.1.745', message='', time=4)))
    assert m.view('a')['job'] == {**m.view('a')['job'], 'state': 'done', 'message': '已更新到 系统层 0.2.34、客户端 0.1.745'}


@pytest.mark.parametrize('state', ['failed', 'rolled_back'])
def test_install_failure_is_reported(manager, state):
    m, _ = manager
    cmd = installing(m)
    m.acknowledge('a', dict(**cmd, state='accepted'))
    m.heartbeat('a', dict(instance='new', boot='boot-1'), {**OFFER, 'job': dict(state=state, message='自检没过', time=2)})
    assert (m.view('a')['job']['state'], m.view('a')['job']['message']) == ('failed', '自检没过')


def test_install_lost_ack_and_timeout(manager):
    m, clock = manager
    installing(m)
    m.heartbeat('a', CAP, {**OFFER, 'job': dict(state='preparing', message='正在准备', time=2)})
    assert m.view('a')['job']['state'] == 'accepted'
    clock[0] += 1501
    assert m.view('a')['job']['state'] == 'unknown'


def test_install_needs_an_offer_and_a_matching_confirmation(manager):
    m, _ = manager
    for update in (None, 'x', dict(client='', system=''), dict(client='0.1.745; reboot', system=['0.2.34'])):
        m.heartbeat('a', CAP, update)
        with pytest.raises(ValueError):
            m.request('a', 'install', 'login', prepare=True)
    m.heartbeat('a', CAP, OFFER)
    with pytest.raises(ValueError):
        m.request('a', 'install', 'login')
    token = m.request('a', 'install', 'login', prepare=True)['token']
    m.heartbeat('a', CAP, {**OFFER, 'client': '0.1.746'})           # 确认框开着时又出了新版本
    with pytest.raises(ValueError):
        m.request('a', 'install', 'login', token=token)


async def test_update_is_offered_on_the_status_page(client):
    await client.post('/admin/api/setup', json={'password': 'pass-1234'})
    await client.post('/kiosk/reports', json=dict(device='a', control=CAP, update=OFFER))
    items = (await (await client.get('/admin/api/status')).json())['attention']
    assert [i['sub'] for i in items if i['text'].endswith('可以更新')] == ['客户端 0.1.745、系统层 0.2.34']
