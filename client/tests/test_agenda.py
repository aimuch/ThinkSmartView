"""同一批输入走设备实际调度、传给页面的 JSON 和浏览器的预览。"""
import datetime as dt
import json
import pathlib
import shutil
import subprocess
from types import SimpleNamespace

import pytest

import test_barge_in  # noqa: F401  沿用客户端测试的音频替身
from thinksmart_client import alarms, app, broadcast, recurrence

V2 = pathlib.Path(__file__).resolve().parents[1] / 'web' / 'v2'


def preview(ui, now):
    if not shutil.which('node'):
        pytest.skip('node not installed')
    script = (V2 / 'agenda.js').read_text() + r"""
const DAYS_TEXT = { workdays: '工作日', weekend: '周末', daily: '每天' };
const {ui, now} = JSON.parse(require('node:fs').readFileSync(0, 'utf8'));
const original = JSON.stringify(ui);
const data = buildAgenda(ui, new Date(now * 1000));
require('node:assert/strict').equal(JSON.stringify(ui), original);
console.log(JSON.stringify(data.items.map(x => [x.at.getTime()/1000, x.title])));
"""
    result = subprocess.run(['node', '-e', script], check=True, capture_output=True, text=True,
                            input=json.dumps({'ui': ui, 'now': now.timestamp()}))
    return json.loads(result.stdout)


@pytest.mark.parametrize('first', [dt.date(2026, 12, 1), dt.date(2026, 2, 1), dt.date(2028, 1, 1)])
def test_preview_matches_device(first, tmp_path):
    now = dt.datetime.combine(first, dt.time(8))
    clock = alarms.Alarms(tmp_path, clock=now.timestamp)
    expected = []
    end = (first.replace(day=28) + dt.timedelta(days=4)).replace(day=28) + dt.timedelta(days=4)
    end = dt.datetime.combine(end.replace(day=1), dt.time())
    for rule in ({'type': 'daily'}, {'type': 'monthly', 'day': 31},
                 {'type': 'weekly', 'days': [2, 7]}, {'type': 'workdays'}):
        clock.create('alarm', rule['type'], time='07:00', repeat=rule)
        at = alarms.next_time(rule, '07:00', now)
        while at < end:
            expected.append([at.timestamp(), rule['type']])
            at = alarms.next_time(rule, '07:00', at)
    clock.create('timer', 'timer', minutes=15)
    items = [{'id': str(i), 'time': time, 'days': days, 'on': True, 'what': ['weather'], 'say': ''}
             for i, (time, days) in enumerate([('09:00', 'workdays'), ('19:00', [5]), ('13:00', 'weekend')])]
    c = SimpleNamespace(broadcast={'items': items}, home=None, cfg={'tasks': [
        {'id': 'late', 'time': '08:30', 'days': 'once', 'prompt': 'today'},
        {'id': 'early', 'time': '07:30', 'days': 'once', 'prompt': 'tomorrow'},
        {'id': 'rest', 'time': '18:30', 'days': 'weekend', 'prompt': 'rest'}]}, broadcast_fired=set())
    day = now
    while day < end:
        for hour in [9, 13, 19]:
            for item, _, at in broadcast.due(c.broadcast, day.replace(hour=hour), set()):
                expected.append([at.timestamp(), broadcast.label(item['time'])])
        for task, _, at in app.Client._due_tasks(c, day.replace(hour=18, minute=30)):
            expected.append([at.timestamp(), task['prompt']])
        day += dt.timedelta(days=1)
    expected += [[now.replace(minute=30).timestamp(), 'today'],
                 [(now + dt.timedelta(hours=23, minutes=30)).timestamp(), 'tomorrow']]
    ui = {'alarms': {'items': [clock.view(i) for i in clock.active()]},
          'broadcast': app.Client.broadcast_view(c), 'tasks': app.Client.tasks_view(c),
          'calendar': recurrence.calendar_view(first)}
    assert sorted(preview(ui, now)) == sorted(expected)


def test_snooze_and_tomorrow_briefing(tmp_path):
    now = dt.datetime(2026, 12, 31, 10)
    clock = alarms.Alarms(tmp_path, clock=now.timestamp)
    normal = clock.create('alarm', '散步', time='18:00', repeat={'type': 'daily'})
    normal['snooze'] = now.replace(hour=11).timestamp()
    c = SimpleNamespace(alarms=clock)
    assert app.Client._reminders_today(c, now) == ['11:00 散步', '18:00 散步']
    assert app.Client._reminders_today(c, now, dt.date(2027, 1, 1)) == ['18:00 散步']
    ui = {'alarms': {'items': [clock.view(normal)]},
          'calendar': recurrence.calendar_view(now.date().replace(day=1))}
    assert preview(ui, now)[:3] == [[normal['snooze'], '散步'], [normal['at'], '散步'],
                                   [(now + dt.timedelta(hours=32)).timestamp(), '散步']]
    assert preview({}, now) == []


@pytest.mark.skipif(not shutil.which('node'), reason='node not installed')
def test_cache_expires_at_event_midnight_clock_rollback_or_new_data():
    script = (V2 / 'agenda.js').read_text() + r"""
const assert = require('node:assert/strict');
const cache = createAgendaCache();
const at = (h, m=0) => new Date(2026, 11, 31, h, m);
const ui = {alarms:{items:[{kind:'alarm', at:+at(10)/1000}]}};
const initial = cache(ui, at(9));
assert.equal(cache(ui, at(9,59)), initial);
const expired = cache(ui, at(10));
assert.equal(expired.items.length, 0);
assert.equal(cache(ui, at(9,59)).items.length, 1);
ui.alarms.items = [];
const empty = cache(ui, at(9,59));
assert.equal(empty.items.length, 0);
assert.equal(cache(ui, at(23,59)), empty);
const year = cache(ui, at(24));
assert.notEqual(year, empty);
assert.equal(year.start, +at(24));
ui.status = {sleep:{enabled:true,start:'21:00',end:'06:00'}};
assert.ok(cache(ui,at(24)).items.length);
ui.status.sleep.enabled=false;
assert.equal(cache(ui,at(24)).items.length, 0);
"""
    subprocess.run(['node', '-e', script], check=True)
