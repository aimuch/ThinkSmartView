"""用固定本地时间跑网页的日程计算，覆盖跨年、调休、月末和贪睡。"""
import pathlib
import shutil
import subprocess

import pytest

V2 = pathlib.Path(__file__).resolve().parents[1] / 'web' / 'v2'


@pytest.mark.skipif(not shutil.which('node'), reason='node not installed')
def test_agenda_projection():
    script = (V2 / 'agenda.js').read_text() + r"""
const assert = require('node:assert/strict');
const DAYS_TEXT = { workdays: '工作日', weekend: '周末', daily: '每天' };
const now = new Date(2026, 11, 31, 10);
const at = (day, hour) => new Date(2026, 11, day, hour).getTime() / 1000;
const ui = {
  today: { holidays: { '2027-01': { 1: {off:true}, 2: {off:false} } } },
  alarms: {items: [
    {kind:'timer', at:at(31,11), label:'timer'},
    {kind:'alarm', at:at(31,11), label:'snooze', rule:{type:'daily'}, time:'07:00', scheduled_at:at(32,7)},
    {kind:'alarm', at:at(31,12), label:'month', rule:{type:'monthly',day:31}, time:'12:00', scheduled_at:at(31,12)},
    {kind:'alarm', at:at(33,8), label:'work', rule:{type:'workdays'}, time:'08:00', scheduled_at:at(33,8)},
    {kind:'reminder', at:at(34,9), label:'weekly', rule:{type:'weekly',days:[7]}, time:'09:00', scheduled_at:at(34,9)}
  ]},
  tasks: {tasks:[{days:'once',time:'11:00',prompt:'today'}, {days:'once',time:'08:00',prompt:'tomorrow'},
    {days:'weekend',time:'18:00',prompt:'rest'}]},
  broadcast:{items:[{on:true,days:'workdays',time:'07:00'}, {on:true,days:[5],time:'19:00'}, {on:false,days:'daily',time:'14:00'}]}
};
const original = JSON.stringify(ui);
const data = buildAgenda(ui, now);
assert.equal(JSON.stringify(ui), original);
assert.equal(+data.end, +new Date(2027,1,1));
const day = n => data.byDay.get(at(n,0)*1000).map(x => x.title);
assert.deepEqual(day(31), ['snooze','today','month']);
assert.deepEqual(day(32), ['snooze','tomorrow','rest','晚间播报']);
assert.deepEqual(day(33), ['snooze','早安播报','work']);
assert.deepEqual(day(34), ['snooze','weekly','rest']);
assert.equal(data.items.filter(x=>x.title==='month').length, 2);
assert.equal(data.items.filter(x=>x.sub==='只一次').length, 2);
const feb = buildAgenda(ui, new Date(2027,0,31,11));
assert.deepEqual(feb.items.filter(x=>x.title==='month').map(x=>x.at.getDate()), [31,28]);
assert.deepEqual(buildAgenda({},now).items, []);
"""
    subprocess.run(['node', '-e', script], check=True)
