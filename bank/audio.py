"""WAV helpers for Timbre's streaming WAV (placeholder header sizes)."""

from __future__ import annotations


def pcm_info(data: bytes) -> dict:
    if len(data) < 44 or data[:4] != b"RIFF":
        return {"ok": False, "duration_s": 0.0, "channels": 0, "rate": 0, "width": 0,
                "payload": 0, "offset": 0}
    channels = int.from_bytes(data[22:24], "little")
    rate = int.from_bytes(data[24:28], "little")
    width = max(1, int.from_bytes(data[34:36], "little") // 8)
    idx = data.find(b"data")
    if idx < 0:
        return {"ok": False, "duration_s": 0.0, "channels": channels, "rate": rate,
                "width": width, "payload": 0, "offset": 0}
    offset = idx + 8
    payload = len(data) - offset
    frames = payload // max(1, channels * width)
    duration = frames / float(rate) if rate else 0.0
    return {"ok": True, "duration_s": duration, "channels": channels, "rate": rate,
            "width": width, "payload": payload, "offset": offset}


def wav_duration_s(data: bytes) -> float:
    return float(pcm_info(data)["duration_s"])


def repair_wav(data: bytes) -> bytes:
    info = pcm_info(data)
    if not info["ok"] or info["payload"] == 0:
        return data
    buf = bytearray(data)
    total = info["offset"] + info["payload"]
    buf[4:8] = (total - 8).to_bytes(4, "little")
    didx = info["offset"] - 8
    buf[didx + 4: didx + 8] = info["payload"].to_bytes(4, "little")
    return bytes(buf[:total])
