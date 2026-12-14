"""Benchmark installed callback code with synthetic data, without opening any streams.

Run with the client's Python environment from its directory, as in docs/ui-review.md.
"""
from collections import deque
import json
import statistics
import time

import numpy as np

from thinksmart_client import __version__
from thinksmart_client.audio import Aec, Audio, Background, OUT_BLOCK, Player


def main():
    # Only exercise the buffer operations. No sound device or native AEC instance is needed.
    audio = Audio.__new__(Audio)
    audio.aec = Aec.__new__(Aec)
    audio.aec._far_pending = deque()
    audio.player = Player()
    audio.background, audio.airplay, audio.call = Background(), Background(), Background()
    audio.muted = False
    data = np.random.default_rng(42).normal(0, 0.2, size=(OUT_BLOCK, 2)).astype('f')
    out = np.empty_like(data)
    audio.player.push(data)
    audio._out_cb(out, len(data), None, None)
    np.testing.assert_array_equal(audio.aec._far_pending.pop(), data.mean(axis=1))
    audio._out_cb(out, len(data), None, None)
    assert not out.any() and not audio.aec._far_pending.pop().any()

    count = 1600
    result = {'version': __version__, 'frames': OUT_BLOCK, 'blocks_per_sample': count}
    for stage in ('reference', 'quiet'):
        samples = []
        for _ in range(5):
            start = time.thread_time()
            if stage == 'reference':
                for _ in range(count):
                    audio.aec.feed_far(data)
            else:
                for _ in range(count):
                    audio._out_cb(out, len(data), None, None)
            samples.append(round((time.thread_time() - start) * 1_000_000 / count, 2))
        result[stage] = {'samples_us': samples, 'median_us': statistics.median(samples)}
    print(json.dumps(result))


if __name__ == '__main__':
    main()
