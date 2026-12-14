"""One device's kiosk reports. Never pass arbitrary page data to the agent."""
import re
import secrets
import time

VIEWS = frozenset("""
main/home main/smart main/plan main/tools main/chat main/welcome main/convo
settings settings/search settings/screen settings/looks settings/net settings/system settings/alarms
settings/home settings/life settings/family settings/kids settings/voice settings/agent
work work/rack work/repo work/desk work/hub
sheet perf wifi home avPack wxSheet stSheet clSheet fzSheet hDetail hConfirm powerOff ring slides
standby apPop photoOv toolsOv tutorOv callView doorView cookOv vidOv camOv qrOv
""".split())
TURNS = ('idle', 'connecting', 'listening', 'thinking', 'speaking')


class ScreenState:
    def __init__(self):
        self.recent = []
        self.stream = None
        self.seq = 0

    def connect(self):
        self.stream = secrets.token_hex(12)
        self.seq = 0
        return self.stream

    def disconnect(self, stream):
        if stream == self.stream:
            self.stream = None
            self.seq = 0

    @property
    def current(self):
        return self.recent[-1] if self.seq else None

    def record(self, data):
        """Return True for a transition, False for a repeat, None for an obsolete report."""
        view, visible = data.get('view'), data.get('visible', True)
        if not isinstance(view, str) or not re.fullmatch(r'[a-zA-Z0-9_/-]{1,80}', view) or type(visible) is not bool:
            raise ValueError
        if self.stream or 'stream' in data:
            seq = data.get('seq')
            if not self.stream or data.get('stream') != self.stream or type(seq) is not int or seq <= self.seq:
                return None
            self.seq = seq
        if self.recent and (self.recent[-1]['view'], self.recent[-1]['visible']) == (view, visible):
            return False
        self.recent.append({'view': view, 'visible': visible, 'at': round(time.time(), 1)})
        del self.recent[:-20]
        return True

    def snapshot(self, client):
        """Read-only, bounded projection. No names, input, messages, history or stream keys."""
        report = self.current
        view = report['view'] if report and report['view'] in VIEWS else None
        turn = getattr(client, 'state', None)
        if turn not in TURNS:
            turn = None
        elif getattr(client, 'abort_pending', None) is not None:
            turn = 'interrupting'
        elif getattr(client, 'recognising', False) or getattr(client, 'awaiting_text', False):
            turn = 'recognising'
        return {'screen': 'reported' if view else 'unknown',
                'view': view, 'visible': report['visible'] if view else None,
                'turn': turn, 'uploading': bool(getattr(client, 'uploading', False)),
                'ringing': bool(getattr(client, 'ring', None))}
