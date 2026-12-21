"""蓝牙语音遥控器的收发（remote_ble.py）：配对、解码、按键、断线。来自 fubin0478/thinksmart-view 的 test_remote_mic.py。
不碰真的蓝牙和麦克风。"""
import base64
import json
import struct
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from thinksmart_client import remote_ble as ble
from thinksmart_client import remote_mic as mic

ADDR = '00:01:02:03:04:05'
CAPS = bytes.fromhex('0b0100020000780000')


def make_link():
    fake_gi = SimpleNamespace(repository=SimpleNamespace(GLib=Mock()))
    fake_dbus = SimpleNamespace(DBusException=RuntimeError, ByteArray=bytes, String=lambda s, **kw: s,
                                UInt32=int, Boolean=bool,
                                ObjectPath=str)
    h, events = Mock(), []
    h.window_open.return_value = False
    h.adapter = '/fake'
    with patch.dict(sys.modules, {'dbus': fake_dbus, 'gi.repository': fake_gi.repository}):
        link = ble.RemoteLink(h, lambda ev, **kw: events.append((ev, kw)))
    link.iface = Mock()
    link.add_inputs = Mock()
    return link, events


class Transport(unittest.TestCase):
    def test_discovery_before_voice_services_resolve(self):
        for name in ('MI RC', 'RC001-MS', 'RC003-MS', '小米蓝牙遥控器 2', '小米蓝牙语音遥控器 2 Pro',
                     'Xiaomi Bluetooth Remote 2', 'XIAOMI Bluetooth Remote 2 Pro'):
            with self.subTest(name=name):
                self.assertTrue(ble.supported({'Name': name}))
        for name in ('Mi Band 2', 'Xiaomi Bluetooth Remote 20', 'RC001 keyboard', 'Other'):
            self.assertFalse(ble.supported({'Name': name, 'Alias': 'MI RC'}))
        self.assertTrue(ble.supported({'Name': 'Mi Remote', 'UUIDs': [ble.ATVV.upper()]}))

    def test_adpcm_split_and_sync(self):
        s = ble.Stream(CAPS)
        self.assertFalse(s.feed(b'\x77' * 77))
        audio = s.feed(b'\x77' * 43)
        self.assertEqual(len(audio), 480)
        self.assertEqual(struct.unpack('<hh', audio[:4]), (11, 41))
        self.assertEqual(s.feed(b'\x77' * 240), audio[-2:] * 480)
        s.feed(b'\0')
        s.sync(bytes.fromhex('0a000000fff000'))
        self.assertEqual(s.state, (-16, 0))
        self.assertEqual(len(s.feed(b'\0' * 120)), 480)
        s.sync(bytes.fromhex('0a0000000000ff'))
        self.assertEqual(s.state, (-16, 0))
        for caps in (b'', bytes.fromhex('0b010001000078'), bytes.fromhex('0b010002000000')):
            with self.assertRaises(ValueError):
                ble.Stream(caps)

    def test_input_only_from_exact_bluetooth_device(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            for n, bus, addr in [(0, '0003', ADDR), (1, '0005', ADDR.lower()), (2, '0005', 'other')]:
                dev = root / f'event{n}/device'
                (dev / 'id').mkdir(parents=True)
                (dev / 'id/bustype').write_text(bus)
                (dev / 'uniq').write_text(addr)
            self.assertEqual(list(ble.matching_inputs(ADDR, root)), ['/dev/input/event1'])
            self.assertFalse(list(ble.matching_inputs('', root)))

    def test_release_keeps_complete_samples_but_cancel_never_flushes(self):
        for submit in (True, False):
            link, events = make_link()
            link.path, link.chars = '/target', {ble.RX: '/rx'}
            link.stream, link.write = ble.Stream(CAPS), Mock()
            link.key('voice', 1)
            link.key('vol_down', 1)
            link.key('vol_down', 0)
            link.command({'action': 'open', 'serial': 1})
            self.assertEqual(link.open_key, 'voice')
            link.changed('/rx', ble.CHAR, {'Value': b'\x77' * 149})
            link.finish(submit)
            chunks = [base64.b64decode(e['pcm']) for k, e in events if k == 'audio']
            expected = ble.Stream(CAPS).feed(b'\x77' * 240)
            self.assertEqual(b''.join(chunks), expected[:596 if submit else 480])
            self.assertEqual([e['submit'] for k, e in events if k == 'end'], [submit])

    def test_pairing_requires_selected_remote_and_gatt(self):
        link, _events = make_link()
        path, service = '/fake/remote', '/fake/remote/service1'
        dev = {'Name': 'Xiaomi Bluetooth Remote 2', 'Address': ADDR, 'Adapter': '/fake'}
        objs = {path: {ble.DEVICE: dev}, '/fake/other': {ble.DEVICE: {**dev, 'Name': 'Keyboard'}}}
        link.h.objects.return_value = objs
        self.assertEqual(ble.KEYS[63], 'voice')
        link.h.props.side_effect = lambda p, i: dev if i == ble.DEVICE else {'PairableTimeout': 90}
        link.command({'action': 'scan'})
        link.tick()
        self.assertEqual(len(link.candidates), 1)
        with self.assertRaises(ValueError):
            link.command({'action': 'pair', 'id': ADDR})
        self.assertFalse(link.iface.return_value.Pair.called)
        link.command({'action': 'pair', 'id': next(iter(link.candidates))})
        self.assertEqual(link.pairing, path)
        self.assertTrue(link.iface.return_value.Pair.called)
        self.assertEqual(link.h.set_prop.call_args.args[-2:], ('Pairable', True))
        link.iface.return_value.Pair.call_args.kwargs['reply_handler']()
        self.assertEqual(link.h.set_prop.call_args_list[-2].args[-2:], ('Pairable', False))
        self.assertEqual(link.h.set_prop.call_args.args[-2:], ('PairableTimeout', 90))
        dev.update(Paired=True, Connected=True, ServicesResolved=True)
        link.tick()
        self.assertFalse(link.address)
        self.assertFalse(link.iface.return_value.StartNotify.called)
        objs[service] = {ble.SERVICE: {'UUID': ble.ATVV}}
        for uuid in (ble.TX, ble.CTL, ble.RX):
            objs[service + uuid] = {ble.CHAR: {'Service': service, 'UUID': uuid, 'Flags': ['write']}}
        link.next_attempt = 0
        link.tick()
        self.assertFalse(link.address)
        obj = link.iface.return_value
        self.assertEqual(obj.StartNotify.call_count, 2)
        self.assertEqual(obj.WriteValue.call_args.args[0], ble.QUERY)
        link.changed('/other', ble.CHAR, {'Value': CAPS})
        self.assertFalse(link.address)
        link.changed(service + ble.CTL, ble.CHAR, {'Value': CAPS})
        self.assertEqual(link.address, ADDR)
        self.assertTrue(link.old_status['ready'])
        self.assertNotIn(ADDR, json.dumps(link.old_status))
        link.close()
        self.assertEqual(obj.StopNotify.call_count, 2)
        self.assertFalse(obj.RemoveDevice.called)

    def test_expired_scan_and_phone_window(self):
        link, _ = make_link()
        link.h.window_open.return_value = True
        with self.assertRaises(ValueError):
            link.command({'action': 'scan'})
        self.assertFalse(link.iface.called)
        link.h.window_open.return_value = False
        link.command({'action': 'scan'})
        link.scan_until = time.monotonic() - 1
        self.assertFalse(link.tick())
        self.assertTrue(link.iface.return_value.StopDiscovery.called)

    def test_non_bonded_link_rejected_and_cancel_restores_adapter(self):
        link, _ = make_link()
        link.pairing = '/remote'
        link.h.props.return_value = {'PairableTimeout': 120}
        link.begin_bond()
        link.cancel_pair()
        self.assertEqual(link.h.set_prop.call_args_list[-2].args[-2:], ('Pairable', False))
        self.assertEqual(link.h.set_prop.call_args.args[-2:], ('PairableTimeout', 120))
        link.pairing = '/remote'
        link.connect({'/remote': {ble.DEVICE: {'Paired': True, 'Bonded': False}}}, time.monotonic())
        self.assertFalse(link.address or link.pairing or link.stream)
        self.assertFalse(link.h.trust.called)

    def test_gatt_session_gate_timeout_and_release(self):
        link, events = make_link()
        link.path = '/target'
        link.stream = ble.Stream(CAPS)
        link.write = Mock()
        link.chars = {ble.RX: '/rx'}
        audio = {'Value': b'\x77' * 120}
        link.changed('/rx', ble.CHAR, audio)
        self.assertFalse(any(e[0] == 'audio' for e in events))
        link.control(b'\x08')
        link.key('voice', 1)
        self.assertEqual(sum(e[0] == 'key' for e in events), 1)
        link.command({'action': 'open', 'serial': 55})
        self.assertFalse(link.write.called)
        link.command({'action': 'open', 'serial': 1})
        link.write.assert_called_once_with(b'\x0c\0')
        link.control(b'\x04\0\x02\x07')
        link.changed('/rx', ble.CHAR, audio)
        self.assertEqual(events[-1][0], 'audio')
        link.key('voice', 0)
        link.write.assert_called_with(b'\r\x07')
        self.assertLessEqual(next(v['released'] for k, v in events if k == 'end'), time.monotonic())
        link.control(b'\0')
        link.changed('/rx', ble.CHAR, audio)
        self.assertEqual([e[1]['submit'] for e in events if e[0] == 'end'], [True])
        link.key('tv', 1)
        link.command({'action': 'open', 'serial': 2})
        link.last_data -= 3
        link.tick()
        self.assertFalse(link.open_key)
        self.assertEqual([e[1]['submit'] for e in events if e[0] == 'end'], [True, False])

    def test_battery_and_early_release(self):
        link, events = make_link()
        link.stream = ble.Stream(CAPS)
        link.battery_path = '/battery'
        link.read_battery()
        reply = link.iface.return_value.ReadValue.call_args.kwargs['reply_handler']
        reply([88])
        self.assertEqual(link.old_status['battery'], 88)
        link.key('voice', 1)
        link.key('voice', 0)
        self.assertEqual([e[1] for e in events if e[0] == 'end'], [{'serial': 1, 'submit': False}])
        link.command({'action': 'open', 'serial': 1})
        self.assertFalse(link.open_key)
        link.detach()
        reply([55])
        self.assertIsNone(link.battery)

    def test_repeats_are_scoped_to_one_hardware_press(self):
        link, events = make_link()
        link.stream = ble.Stream(CAPS)
        with patch.object(ble.time, 'monotonic', side_effect=[10, 10.04, 10.2, 10.3, 10.5, 10.6]):
            for value in (1, 2, 2, 0, 2, 1):
                link.key('up', value)
        self.assertEqual([(v['serial'], v['repeat']) for k, v in events if k == 'key'],
                         [(1, False), (1, True), (2, False)])

    def test_boot_stagger_and_reconnect_only_for_the_bound_device(self):
        link, _ = make_link()
        link.address = ADDR
        now = time.monotonic()
        link.connect({}, now)
        self.assertFalse(link.error)
        link.connect({}, now + 21)
        self.assertTrue(link.error)
        link.changed('/fake', ble.ADAPTER, {'Powered': True})
        self.assertEqual(link.next_attempt, 0)
        path = '/fake/dev_' + ADDR.replace(':', '_')
        link.connect({path: {ble.DEVICE: {'Paired': True, 'Bonded': True, 'Address': ADDR}}}, now + 23)
        self.assertFalse(link.error)
        self.assertTrue(link.iface.return_value.Connect.called)
        self.assertEqual(link.retry, 4)
        delay = link.next_attempt
        self.assertGreater(delay, now + 23)
        link.changed('/fake/phone', ble.DEVICE, {'Connected': True})
        self.assertEqual(link.next_attempt, delay)
        link.changed(path, ble.DEVICE, {'ServicesResolved': True})
        self.assertEqual(link.next_attempt, 0)

    def test_input_loss_cancels_press_and_reopens_without_waiting_for_maintenance(self):
        link, events = make_link()
        link.stream = ble.Stream(CAPS)
        link.write = Mock()
        link.watches['test'] = 12, 15
        link.next_attempt = time.monotonic() + 20
        link.key('tv', 1)
        link.command({'action': 'open', 'serial': 1})
        with patch.object(ble.os, 'read', return_value=b''), patch.object(ble.os, 'close'):
            self.assertFalse(link.input_ready(12, 0, 'test'))
        self.assertFalse(link.held or link.watches or link.open_key)
        self.assertLessEqual(link.next_attempt, time.monotonic())
        self.assertIn(('end', {'serial': 1, 'submit': False}), events)

    def test_hid_dropped_release_never_submits_truncated_speech(self):
        link, events = make_link()
        link.stream = ble.Stream(CAPS)
        link.write = Mock()
        link.key('voice', 1)
        link.command({'action': 'open', 'serial': 1})
        raw = b''.join(ble.EVENT.pack(0, 0, *e) for e in (
            (0, 3, 0), (1, 63, 0), (1, 115, 1), (0, 0, 0), (1, 103, 1)))
        with patch.object(ble.os, 'read', return_value=raw):
            self.assertTrue(link.input_ready(12, 0, 'test'))
        self.assertIn(('end', {'serial': 1, 'submit': False}), events)
        self.assertEqual([v['key'] for k, v in events if k == 'key'], ['voice', 'up'])


class MultiTransport(unittest.TestCase):
    caps = bytes.fromhex('0b0100020300a00000')
    start = bytes.fromhex('04030201')
    release = bytes((0, 2))

    def ready(self, model='chromecast', caps=None, number=None):
        link, events = make_link()
        path = link.pairing = '/fake/one'
        name = 'Chromecast Remote' if model == 'chromecast' else 'MI RC'
        dev = dict(Paired=True, Connected=True, ServicesResolved=True, Name=name, Address=ADDR)
        service = path + '/service'
        objs = {path:{ble.DEVICE:dev}, service:{ble.SERVICE:{'UUID':ble.ATVV}}}
        for i, uuid in enumerate((ble.CTL, ble.TX, ble.RX, ble.MODEL_NUMBER)):
            objs[service + '/c' + str(i)] = {ble.CHAR:dict(Service=service, UUID=uuid, Flags=['write'])}
        link.iface.return_value.ReadValue.return_value = number or b''
        link.write = Mock()
        link.connect(objs, time.monotonic())
        link.write.assert_called_once_with(ble.GOOGLE_QUERY if model == 'chromecast' else ble.QUERY)
        link.write.reset_mock()
        link.control(caps or self.caps)
        return link, events

    def test_scan_preserves_model_and_evicts_stale_results(self):
        link, events = make_link()
        path = '/fake/one'
        dev = dict(Name='RC001-MS', Address=ADDR, Adapter='/fake', Paired=True,
                   Connected=True, ServicesResolved=True)
        service = path + '/s'
        objects = {path: {ble.DEVICE: dev}, service: {ble.SERVICE: {'UUID': ble.ATVV}}}
        for i, uuid in enumerate((ble.CTL, ble.TX, ble.RX)):
            objects[service + str(i)] = {ble.CHAR: dict(Service=service, UUID=uuid, Flags=['write'])}
        link.h.objects.return_value = objects
        link.h.props.return_value = dev
        link.command(dict(action='scan'))
        link.tick()
        stale = next(iter(link.candidates))
        objects.pop(path)
        link.tick()
        self.assertFalse(link.candidates)
        objects[path] = {ble.DEVICE: dev}
        link.tick()
        current = next(iter(link.candidates))
        self.assertNotEqual(current, stale)
        dev['Name'] = 'MI RC'
        link.command(dict(action='pair', id=current))
        link.tick()
        link.control(CAPS)
        self.assertIn(('bound', dict(address=ADDR, model='rc001')), events)

    def test_late_pair_callback_cannot_cancel_a_new_attempt(self):
        link, _ = make_link()
        dev = dict(Name='MI RC', Address=ADDR, Adapter='/fake')
        link.h.objects.return_value = {'/fake/one': {ble.DEVICE: dev}}
        link.h.props.side_effect = lambda p, i: dev if i == ble.DEVICE else {'PairableTimeout': 60}
        for attempt in range(2):
            link.command(dict(action='scan'))
            link.tick()
            link.command(dict(action='pair', id=next(iter(link.candidates))))
            if attempt == 0:
                old = link.iface.return_value.Pair.call_args.kwargs
                link.cancel_pair()
        old['reply_handler']()
        old['error_handler'](RuntimeError())
        self.assertEqual(link.pairing, '/fake/one')
        self.assertEqual(link.old_timeout, 60)

    def test_key_release_and_repeat_without_scan_code(self):
        for model, scan, key in [('chromecast', 0xc0077, 'youtube'), ('rc001', 0x700f1, 'back'),
                                 ('rc003', 0x700f1, 'back')]:
            link, events = self.ready(model, self.caps if model == 'chromecast' else CAPS, model.encode())
            def send(*packets):
                raw = b''.join(ble.EVENT.pack(0, 0, *e) for e in packets)
                with patch.object(ble.os, 'read', return_value=raw):
                    self.assertTrue(link.input_ready(12, 0, 'remote'))
            send((4, 4, scan), (1, 256, 1), (0, 0, 0))
            _, serial = link.held[key]
            link.held[key] = (0, serial)
            send((1, 256, 2), (0, 0, 0), (1, 256, 0), (0, 0, 0))
            self.assertFalse(link.held)
            self.assertEqual([v['key'] for e, v in events if e == 'key'], [key, key])
            self.assertIn(('release', dict(key=key, serial=serial)), events)

    def test_toggle_ignores_tap_audio_and_stops_even_while_opening(self):
        for early in (True, False):
            link, events = self.ready()
            link.control(self.start)
            link.control(bytes((8,)))
            if not early:
                link.command(dict(action='open', serial=1, toggle=True))
                link.changed(link.chars[ble.RX], ble.CHAR, {'Value': bytes(160)})
            link.control(self.release)
            link.control(bytes((8,)))
            if early:
                link.command(dict(action='open', serial=1, toggle=True))
            link.control(bytes((4, 0, 2, 0)))
            self.assertFalse(link.open_key)
            self.assertFalse(any(k == 'audio' for k, v in events))
            self.assertEqual([v['submit'] for k, v in events if k == 'end'], [False])
            link.write.assert_called_with(bytes((13, 0)))

    def test_google_unexpected_stream_replacement_does_not_mix_sentences(self):
        link, events = self.ready()
        link.control(self.start)
        link.command(dict(action='open', serial=1))
        link.control(bytes((4, 3, 2, 2)))
        link.changed(link.chars[ble.RX], ble.CHAR, {'Value': bytes(160)})
        link.control(self.release)
        self.assertEqual([v['submit'] for k, v in events if k == 'end'], [False])
        self.assertFalse(any(k == 'audio' for k, v in events))

    def test_caps_bad_frame_length_does_not_leave_pairing_open(self):
        for size in (0, 513):
            link, _ = self.ready(caps=bytes((11, 1, 0, 2, 3, size >> 8, size & 255, 0, 0)))
            self.assertFalse(link.stream or link.pairing or link.address)
            self.assertIn('16 kHz', link.error)

    def test_google_fallback_key_belongs_to_its_layout(self):
        for code in (139, 377, 41):
            key = ble.input_key('chromecast', None, code)
            self.assertEqual(key, 'key_' + str(code))
            self.assertEqual(mic._mapping({key: 'album'}, 'chromecast')[key], 'album')

    def test_model_suffixes_and_lookalikes(self):
        for name, expected in [('MI RC001-MS', 'rc001'), ('Xiaomi RC003-MS', 'rc003'),
                               ('MI RC001-MS keyboard', ''), ('RC003 Plus', '')]:
            self.assertEqual(ble.identify({'Name': name}), expected)

    def test_forget_when_bluez_has_already_removed_device(self):
        link, events = self.ready()
        link.h.device_path.return_value = None
        link.command(dict(action='forget'))
        self.assertFalse(link.address or link.path or link.stream)
        self.assertFalse(link.old_status['ready'])
        self.assertIn(('bound', {'address': ''}), events)

    def test_toggle_has_one_real_open_notice_and_no_late_restart(self):
        link, events = self.ready()
        link.control(self.start)
        link.command(dict(action='open', serial=1, toggle=True))
        link.control(self.release)
        self.assertFalse(any(e == 'toggle_ready' for e, _ in events))
        for _ in range(2):
            link.control(bytes((4, 0, 2, 0)))
        link.control(bytes((8,)))
        link.control(bytes((4, 0, 2, 0)))
        self.assertEqual([v['serial'] for e, v in events if e == 'toggle_ready'], [1])
        self.assertFalse(link.open_key)

    def test_name_filter_and_scoped_usages(self):
        self.assertTrue(ble.supported({'Name':'Chromecast Remote'}))
        for name in ('Chromecast', 'Google TV', 'Chromecast Remote Keyboard'):
            self.assertFalse(ble.supported({'Alias':'Chromecast Remote', 'Name':name, 'UUIDs':[ble.ATVV]}))
        for scan, expected in ((0xc0077,'youtube'), (0xc0078,'netflix'), (0xc0189,'source'), (0xc00e2,'mute')):
            self.assertEqual(ble.input_key('chromecast', scan, 63), expected)
            self.assertEqual(ble.input_key('rc003', scan, 63), 'voice')
        self.assertEqual(ble.input_key('rc001', 0x700f1, 63), 'back')

    def test_xiaomi_model_and_unchanged_open(self):
        for model in ('rc001','rc003'):
            link, events = self.ready(model, CAPS, model.upper().encode())
            self.assertEqual(link.model, model)
            self.assertIn(('bound', dict(address=ADDR,model=model)),events)
            link.key('voice',1)
            link.command(dict(action='open', serial=1, toggle=True))
            link.write.assert_called_once_with(bytes((12,0)))
            link.changed(link.chars[ble.RX], ble.CHAR, {'Value':bytes(120)})
            self.assertEqual(len(base64.b64decode(events[-1][1]['pcm'])),480)
            link.key('voice',0)
            self.assertTrue(any(k=='end' and v['submit'] for k,v in events))

    def test_google_rejects_unsupported_caps_before_binding(self):
        for caps in (CAPS, bytes.fromhex('0b0100010300800000')):
            link, events = self.ready(caps=caps)
            self.assertFalse(link.address or link.stream or link.pairing)
            self.assertFalse(any(k=='bound' for k,v in events))

    def test_google_physical_no_double_open_and_tail(self):
        for size in (128,160):
            link, events = self.ready(caps=bytes((11,1,0,2,3,0,size,0,0)))
            link.key('voice',1)
            link.control(bytes((8,)))
            link.control(self.start)
            link.control(self.start)
            link.command(dict(action='open',serial=1))
            link.key('voice',0)
            self.assertEqual(link.stream.sid, 1)
            self.assertEqual(sum(k=='key' for k,v in events),1)
            link.write.assert_not_called()
            for n in (61, size-61, 21):
                link.changed(link.chars[ble.RX], ble.CHAR, {'Value':bytes(n)})
            link.control(self.release)
            link.changed(link.chars[ble.RX], ble.CHAR, {'Value':bytes(160)})
            self.assertEqual(sum(len(base64.b64decode(v['pcm'])) for k,v in events if k=='audio'),(size+21)*4)
            self.assertEqual([v['submit'] for k,v in events if k=='end'],[True])

    def test_google_toggle_short_tap_and_second_press(self):
        for early in (True,False):
            link, events = self.ready()
            link.control(self.start)
            if early:
                link.control(self.release)
            link.command(dict(action='open',serial=1,toggle=True))
            if not early:
                link.control(self.release)
            link.write.assert_called_once_with(bytes((12,0)))
            link.changed(link.chars[ble.RX], ble.CHAR, {'Value':bytes(160)})
            self.assertFalse(any(k=='audio' for k,v in events))
            link.control(bytes((4,0,2,0)))
            link.changed(link.chars[ble.RX], ble.CHAR, {'Value':bytes(160)})
            link.control(bytes((8,)))
            link.control(self.start)
            link.control(self.release)
            self.assertEqual([v['submit'] for k,v in events if k=='end'],[True])
            self.assertEqual(sum(k=='key' for k,v in events),1)
            self.assertFalse(link.open_key)

    def test_google_unclaimed_tap_late_software_start_and_disconnect(self):
        link, events = self.ready()
        link.control(bytes((4,0,2,0)))
        link.write.assert_called_with(bytes((13,0)))
        link.control(self.start)
        link.changed(link.chars[ble.RX], ble.CHAR, {'Value':bytes(160)})
        link.arm_until = 0
        link.tick()
        link.command(dict(action='open',serial=1,toggle=True))
        link.control(self.release)
        self.assertFalse(any(k=='audio' for k,v in events))
        self.assertFalse(link.open_key)
        self.assertEqual([v['submit'] for k,v in events if k=='end'],[False])
        link, events = self.ready()
        link.control(self.start)
        link.command(dict(action='open',serial=1,toggle=True))
        link.control(self.release)
        link.changed(link.path,ble.DEVICE,{'Connected':False})
        self.assertFalse(link.stream)
        self.assertEqual(link.google.phase,'idle')
        self.assertEqual([v['submit'] for k,v in events if k=='end'],[False])

    def test_google_toggle_timeout_and_failure(self):
        for ok in (True,False):
            link, events = self.ready()
            link.control(self.start)
            link.command(dict(action='open',serial=1,toggle=True))
            link.control(self.release)
            if ok:
                link.control(bytes((4,0,2,0)))
                link.started -= 20
                link.tick()
            else:
                link.control(bytes((12,)))
            self.assertFalse(link.open_key)
            self.assertEqual([v['submit'] for k,v in events if k=='end'],[ok])


class HelperWiring(unittest.TestCase):
    """bt_helper.py 里接遥控器的那几处：D-Bus 用替身。"""
    def setUp(self):
        import importlib
        method = lambda *a, **k: (lambda f: f)
        service = SimpleNamespace(Object=type('Object', (), {'__init__': lambda self, *a: None}), method=method)
        fake = SimpleNamespace(DBusException=type('DBusException', (Exception,), {}), Boolean=bool, UInt32=int, String=str, Interface=Mock(),
                               SystemBus=Mock(), service=service, mainloop=SimpleNamespace(glib=Mock()))
        glib = SimpleNamespace(MainLoop=Mock(), timeout_add=Mock(return_value=1), timeout_add_seconds=Mock(), idle_add=Mock(), source_remove=Mock())
        mods = {'dbus': fake, 'dbus.mainloop': fake.mainloop, 'dbus.mainloop.glib': fake.mainloop.glib, 'dbus.service': service,
                'gi': SimpleNamespace(), 'gi.repository': SimpleNamespace(GLib=glib), 'remote_ble': SimpleNamespace(RemoteLink=self.link)}
        p = patch.dict(sys.modules, mods)
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(sys.modules.pop, 'thinksmart_client.bt_helper', None)
        sys.modules.pop('thinksmart_client.bt_helper', None)
        self.mod = importlib.import_module('thinksmart_client.bt_helper')
        self.said = []
        self.mod.out = self.said.append
        self.h = self.mod.Helper()
        self.h.adapter = '/fake'
        self.h.set_prop = Mock()

    def link(self, helper, emit, address, model):
        self.emit, self.made = emit, (address, model)
        return Mock(pairing='', path='', scan_until=0, pair_until=0, subscribed=[])

    def test_configure_commands_and_errors(self):
        self.h.command({'cmd': 'remote', 'action': 'configure', 'epoch': 3, 'enabled': True, 'address': ADDR, 'model': 'rc003'})
        self.assertEqual(self.made, (ADDR, 'rc003'))
        self.emit('key', key='ok', serial=1)
        self.assertEqual(self.said[-1], {'remote': {'event': 'key', 'epoch': 3, 'key': 'ok', 'serial': 1}})
        self.h.command({'cmd': 'remote', 'action': 'scan', 'epoch': 2})          # 旧的编号：不理
        self.h.remote.command.assert_not_called()
        self.h.remote.command.side_effect = ValueError('请先关闭手机配对窗口')
        self.h.command({'cmd': 'remote', 'action': 'scan', 'epoch': 3})
        self.assertEqual(self.said[-1]['remote']['error'], '请先关闭手机配对窗口')
        old = self.h.remote
        old.path = '/fake/remote'
        self.h.bus.get_object.reset_mock()
        self.h.command({'cmd': 'remote', 'action': 'configure', 'epoch': 4, 'enabled': False})
        old.close.assert_called_once()
        self.h.bus.get_object.assert_called_with('org.bluez', '/fake/remote')    # 关了就断开，按键不会跑去屏幕
        self.assertIsNone(self.h.remote)

    def test_a_remote_is_not_a_phone(self):
        dev = lambda name, **kw: {self.mod.DEVICE: {'Address': name, 'Alias': name, 'Paired': True, **kw}}
        self.h.objects = lambda: {'/fake': {self.mod.ADAPTER: {'Powered': True}}, '/fake/a': dev('phone'),
                                  '/fake/b': dev('remote', UUIDs=[ble.ATVV])}
        self.assertEqual([d['name'] for d in self.h.state()['devices']], ['phone'])

    def test_pairing_the_chosen_remote_needs_no_phone_window(self):
        self.h.remote = Mock(pairing='/fake/r', pair_until=time.monotonic() + 30, scan_until=0)
        self.h.agent._allow('/fake/r')
        with self.assertRaises(self.mod.Rejected):
            self.h.agent._allow('/fake/other')
        self.h.open_window = Mock()
        self.h.command({'cmd': 'window', 'seconds': 60})                         # 配遥控器时不开手机的窗口
        self.h.open_window.assert_not_called()

    def test_changes_reach_the_remote(self):
        self.h.remote = Mock(pairing='', path='/fake/r', subscribed=['/fake/r/c'])
        self.h._changed(self.mod.DEVICE, {'Connected': False}, [], path='/fake/r')
        self.h.remote.changed.assert_called_once_with('/fake/r', self.mod.DEVICE, {'Connected': False})
        self.h._removed('/fake/other', [])
        self.h.remote.detach.assert_not_called()
        self.h._removed('/fake/r/c', [])
        self.h.remote.detach.assert_called_once()
        self.h._owner('', '', '')
        self.h.remote.offline.assert_called_once()
