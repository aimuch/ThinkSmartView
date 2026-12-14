"""Read-only diagnostic projection. No transcript, credentials, addresses or raw service errors."""
from collections import defaultdict
import time

from core import billing
from core.admin import presence
from core.agent import health
from core.utils import device_settings


def collect(connected):
    now = int(time.time())
    start = (now // 3600 - 167) * 3600
    seen = presence.snapshot(connected)
    try:
        names = {k: str(v.get('name') or '')[:48] for k, v in device_settings.all_devices().items()}
    except Exception:
        names = {}
    try:
        totals = billing.db().hourly_outcomes(start, now + 1)
    except Exception:
        totals = None
    return project(start, now, health.history_snapshot(start), seen, names, totals)


def project(start, now, history, seen, names, totals):
    """One time base for service counters, device observations and first-audio measurements."""
    start = start // 3600 * 3600
    live = {r['device_id']: r for r in seen}
    ids = set(live)
    for devices in history['online'].values():
        ids.update(devices)
    ids.update(e['device'] for e in history['events'] if e.get('device'))
    by_tail = defaultdict(set)
    keys = {d: health.device_key(d) for d in ids}
    for d in ids | set(names):
        by_tail[d[-5:]].add(d)
    devices = {}
    for d in sorted(ids):
        current = live.get(d, {})
        devices[keys[d]] = dict(name=names.get(d) or '设备 ' + d[-5:], state=current.get('state', 'unknown'),
                                version=current.get('version', ''), last=current.get('last_seen'))
    turns = []
    for row in history['turns']:
        stamp, tail, *values = row
        ms = values[:4]
        if not start <= stamp <= now or not isinstance(tail, str):
            continue
        if not all((i == 2 and x is None) or (isinstance(x, int) and 0 <= x <= 120000)
                   for i, x in enumerate(ms)):
            continue
        if len(row) > 7:
            key = row[7] if isinstance(row[7], str) and row[7] in devices else ''
        else:
            matches = by_tail[tail]
            key = keys.get(next(iter(matches)), '') if len(matches) == 1 else ''
        turns.append([stamp, key, *ms, bool(row[6])])
    llm = {h: [n - bad, bad] for h, n, bad in totals or []}
    hours = []
    for hour in range(start, now + 1, 3600):
        h = str(hour)
        counts = history['hours'].get(h, {})
        hours.append(dict(t=hour, seen=[keys[d] for d in history['online'].get(h, [])],
                          asr=counts.get('asr', [0, 0]), tts=counts.get('tts', [0, 0]),
                          ext=counts.get('ext', [0, 0]), llm=llm.get(hour, [0, 0]) if totals is not None else None))
    events = [{'t': int(e['t']), 'kind': e['kind'], 'device': keys.get(e.get('device'), '')}
              for e in history['events'] if start <= e['t'] <= now
              and e.get('kind') in ('online', 'offline', 'start', 'update', 'ok', 'error')]
    return dict(ok=True, now=now, devices=devices, hours=hours, turns=turns, events=events,
                capped=len(history['turns']) == health.MAX_TURNS, billing=totals is not None)
