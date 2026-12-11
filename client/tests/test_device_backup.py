"""这台设备的设置备份和换机（backup.py）：只打包、只换 PARTS 里的东西。"""
import io
import tarfile

import pytest

from thinksmart_client import backup


def test_make_and_restore_roundtrip(tmp_path):
    src, dst = tmp_path / 'old', tmp_path / 'new'
    (src / '.config/thinksmart-client').mkdir(parents=True)
    (src / '.config/thinksmart-client/config.json').write_text('{"brightness": 40}')
    (src / '.local/share/thinksmart-client/toolbox').mkdir(parents=True)
    (src / '.local/share/thinksmart-client/toolbox/vocab_book.json').write_text('[{"w": "apple"}]')
    (src / '.local/share/thinksmart-client/avatar-pack').mkdir(parents=True)     # 不放进去
    (src / '.local/share/thinksmart-client/avatar-pack/x.webp').write_bytes(b'x' * 10)
    blob = backup.make(src, {'device': 'd1'})
    (dst / '.config/thinksmart-client').mkdir(parents=True)
    (dst / '.config/thinksmart-client/config.json').write_text('{"brightness": 90}')
    assert backup.restore(blob, dst) == 2
    assert (dst / '.config/thinksmart-client/config.json').read_text() == '{"brightness": 40}'
    assert (dst / '.config/thinksmart-client/config.json.before-restore').read_text() == '{"brightness": 90}'
    assert (dst / '.local/share/thinksmart-client/toolbox/vocab_book.json').exists()
    assert not (dst / '.local/share/thinksmart-client/avatar-pack').exists()


def test_restore_refuses_other_paths(tmp_path):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode='w:gz') as tar:
        data = b'evil'
        ti = tarfile.TarInfo('../.bashrc')
        ti.size = len(data)
        tar.addfile(ti, io.BytesIO(data))
    with pytest.raises(ValueError):
        backup.restore(buf.getvalue(), tmp_path)
    assert not (tmp_path.parent / '.bashrc').exists()
