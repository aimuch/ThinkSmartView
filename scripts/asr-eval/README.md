# 语音识别模型对比

在网关服务器上用网关自己的 Python 跑（合成语音只在服务器上，跑完删掉）：

```bash
scp scripts/asr-eval/*.py andy@10.10.10.224:asr-eval/
ssh andy@10.10.10.224 'cd ~/xiaozhi-hub-server/main/xiaozhi-server && nice -n 10 .venv/bin/python ~/asr-eval/asr_eval.py'
```

- `asr_eval.py`：30 句家常话（Edge TTS 4 种音色），干净和「远场」（音量小、回声、噪声）两种条件，比较各模型的字错率和耗时。模型目录要先下载到 `models/`。
- `asr_pair.py`：fp32 和 int8 成对比较，120 句 × 四种条件，带 95% 区间。
- `asr_segments.py`：同一个词单独识别和放在整句里识别的对比。

2026-11-08 的结果：合成语音上 X-ASR int8 / fp32 / Qwen3-ASR 0.6B 的字错率都在 1–3%，Qwen3-ASR 慢 6 倍；
单独识别短词只对 18/48，整句里对 29/48。所以网关改成整句识别（`segment_pause_ms: 0`，服务器上整句只要约 0.1 秒），
并换成 X-ASR fp32（远场略好）。改在服务器的 `data/.config.yaml`（`ASR.SherpaXASR.model_dir`、`segment_pause_ms`），
原来的配置备份在 `data/.config.yaml.bak-asr`。热词对这个模型的测试集没有改善。

2026-12-23 用 `asr_pair.py` 复核 fp32 和 int8（每种条件 120 句，字错率）：

| 条件 | fp32 | int8 | 差（95% 区间） | 每句耗时 fp32 / int8 |
| --- | --- | --- | --- | --- |
| 近处干净 | 1.52% | 1.52% | 0 | 136 / 112 ms |
| 3 米，混响 0.5 秒，信噪比 15 dB | 2.15% | 2.24% | +0.09（−0.18～+0.36） | 151 / 119 ms |
| 3 米，混响 0.5 秒，信噪比 8 dB | 6.18% | 6.09% | −0.09（−0.81～+0.54） | 157 / 116 ms |
| 大房间，混响 0.8 秒，信噪比 8 dB | 10.39% | 10.04% | −0.36（−0.90～+0.09） | 155 / 118 ms |

480 句里 int8 更差 6 句、更好 8 句，合成语音上分不出高下；int8 还少占约 430 MB 内存。真人远场录音还没有核对过，线上仍用 fp32。
