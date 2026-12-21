"""Seeded telephony-channel simulation, numpy/scipy only (no network, no model).

Impairments (applied in the order listed for each condition in `CONDITIONS`):
  * `nb`    resample 16 kHz -> 8 kHz (polyphase, anti-aliased) + 300-3400 Hz Butterworth
            band-pass (order 4, zero-phase). Output rate 8 kHz.
  * `g711`  ITU-T G.711 mu-law encode/decode (8-bit companding, same arithmetic as CPython's
            `audioop.lin2ulaw`; a test checks bit-exactness). Output is PCM16 carrying the
            codec's quantisation, not a fmt=7 WAV.
  * `pink`  additive PINK (1/f) Gaussian noise at a target SNR. This is NOT real street or
            babble noise; it is a reproducible broadband stand-in. SNR is measured against the
            ACTIVE speech level (mean power of 20 ms frames within 30 dB of the loudest
            frame), not against the whole clip, so leading/trailing silence does not flatter it.
  * `loss`  packet loss: 20 ms frames each dropped (zeroed, no concealment) with probability p.

All randomness comes from `np.random.default_rng(seed)` with the seed derived from
(`SEED`, key, condition), so every (sentence, condition) pair is reproducible.
"""

from __future__ import annotations

import hashlib
import io
import wave

import numpy as np
from scipy import signal

from bank.audio import pcm_info

from .voice_store import SEED

FRAME_MS = 20


# --------------------------------------------------------------------------- #
# WAV <-> float
# --------------------------------------------------------------------------- #

def decode_wav(data: bytes) -> tuple[np.ndarray, int]:
    info = pcm_info(data)
    if not info["ok"] or info["width"] != 2:
        raise ValueError("expected 16-bit PCM WAV")
    payload = data[info["offset"]: info["offset"] + info["payload"]]
    x = np.frombuffer(payload[: len(payload) // 2 * 2], dtype="<i2").astype(np.float32) / 32768.0
    return x, int(info["rate"])


def encode_wav(x: np.ndarray, rate: int) -> bytes:
    pcm = np.clip(np.round(np.asarray(x, dtype=np.float64) * 32768.0), -32768, 32767).astype("<i2")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm.tobytes())
    return buf.getvalue()


def resample(x: np.ndarray, r_from: int, r_to: int) -> np.ndarray:
    if r_from == r_to:
        return x
    g = int(np.gcd(r_from, r_to))
    return signal.resample_poly(x, r_to // g, r_from // g).astype(np.float32)


def bandpass(x: np.ndarray, fs: int, lo: float = 300.0, hi: float = 3400.0, order: int = 4):
    sos = signal.butter(order, [lo, hi], btype="bandpass", fs=fs, output="sos")
    return signal.sosfiltfilt(sos, x).astype(np.float32)


# --------------------------------------------------------------------------- #
# G.711 mu-law (same arithmetic as audioop.lin2ulaw / ulaw2lin)
# --------------------------------------------------------------------------- #

_SEG_UEND = np.array([0x3F, 0x7F, 0xFF, 0x1FF, 0x3FF, 0x7FF, 0xFFF, 0x1FFF])


def mulaw_encode(pcm16: np.ndarray) -> np.ndarray:
    pcm = (pcm16.astype(np.int32) >> 2)             # 14-bit
    mask = np.where(pcm < 0, 0x7F, 0xFF)
    pcm = np.abs(pcm)
    pcm = np.minimum(pcm, 8159) + 0x21
    seg = np.searchsorted(_SEG_UEND, pcm, side="left")
    uval = np.where(seg >= 8, 0x7F, (seg << 4) | ((pcm >> (np.minimum(seg, 7) + 1)) & 0xF))
    return ((uval ^ mask) & 0xFF).astype(np.uint8)


def mulaw_decode(u: np.ndarray) -> np.ndarray:
    u = (~u.astype(np.int32)) & 0xFF
    t = ((u & 0x0F) << 3) + 0x84
    t = t << ((u & 0x70) >> 4)
    return np.where(u & 0x80, 0x84 - t, t - 0x84).astype(np.int16)


def g711_roundtrip(x: np.ndarray) -> np.ndarray:
    pcm = np.clip(np.round(x * 32768.0), -32768, 32767).astype(np.int16)
    return mulaw_decode(mulaw_encode(pcm)).astype(np.float32) / 32768.0


# --------------------------------------------------------------------------- #
# Noise, level, loss
# --------------------------------------------------------------------------- #

def pink_noise(n: int, rng: np.random.Generator) -> np.ndarray:
    white = rng.standard_normal(n)
    spec = np.fft.rfft(white)
    f = np.arange(spec.size, dtype=np.float64)
    f[0] = 1.0
    spec = spec / np.sqrt(f)
    out = np.fft.irfft(spec, n)
    return (out / (np.std(out) + 1e-12)).astype(np.float32)


def active_power(x: np.ndarray, fs: int, floor_db: float = 30.0) -> float:
    """Mean power over 20 ms frames within `floor_db` of the loudest frame."""
    n = max(1, int(fs * FRAME_MS / 1000))
    m = (len(x) // n) * n
    if m == 0:
        return float(np.mean(x.astype(np.float64) ** 2)) + 1e-12
    fr = x[:m].astype(np.float64).reshape(-1, n)
    p = (fr ** 2).mean(axis=1)
    keep = p >= p.max() * 10 ** (-floor_db / 10)
    return float(p[keep].mean()) + 1e-12


def add_noise(x: np.ndarray, fs: int, snr_db: float, rng: np.random.Generator) -> np.ndarray:
    noise = pink_noise(len(x), rng)
    target = active_power(x, fs) / (10 ** (snr_db / 10.0))
    noise *= np.sqrt(target / (np.mean(noise.astype(np.float64) ** 2) + 1e-12))
    return (x + noise).astype(np.float32)


def packet_loss(x: np.ndarray, fs: int, p: float, rng: np.random.Generator):
    n = int(fs * FRAME_MS / 1000)
    frames = int(np.ceil(len(x) / n))
    drop = rng.random(frames) < p
    y = x.copy()
    for i in np.flatnonzero(drop):
        y[i * n:(i + 1) * n] = 0.0
    return y, float(drop.mean())


def measured_snr(clean: np.ndarray, noisy: np.ndarray, fs: int) -> float:
    d = noisy[: len(clean)] - clean[: len(noisy)]
    return 10 * np.log10(active_power(clean, fs) / (np.mean(d.astype(np.float64) ** 2) + 1e-12))


# --------------------------------------------------------------------------- #
# Conditions
# --------------------------------------------------------------------------- #

CONDITIONS: dict[str, list] = {
    "clean": [],
    "nb8k": ["nb"],
    "mulaw": ["nb", "g711"],
    "noise20": [("pink", 20)],
    "noise10": [("pink", 10)],
    "noise5": [("pink", 5)],
    "loss5": [("loss", 0.05)],
    "phone10": [("pink", 10), "nb", "g711"],
    "phone5": [("pink", 5), "nb", "g711"],
}
LABELS = {
    "clean": "clean 16 kHz", "nb8k": "8 kHz + 300-3400 Hz", "mulaw": "8 kHz + G.711 mu-law",
    "noise20": "pink noise 20 dB", "noise10": "pink noise 10 dB", "noise5": "pink noise 5 dB",
    "loss5": "5% packet loss (20 ms)", "phone10": "phone chain + 10 dB",
    "phone5": "phone chain + 5 dB",
}


def seed_for(key: str, condition: str) -> int:
    d = hashlib.sha256(f"{SEED}|{key}|{condition}".encode()).hexdigest()
    return int(d[:12], 16)


def apply(condition: str, wav: bytes, key: str) -> tuple[bytes, dict]:
    """Return (degraded WAV bytes, info). Deterministic in (SEED, key, condition)."""
    if condition not in CONDITIONS:
        raise KeyError(condition)
    x, fs = decode_wav(wav)
    ref = x.copy()
    rng = np.random.default_rng(seed_for(key, condition))
    info: dict = {"condition": condition, "in_rate": fs}
    for step in CONDITIONS[condition]:
        if step == "nb":
            x = bandpass(resample(x, fs, 8000), 8000)
            fs = 8000
        elif step == "g711":
            x = g711_roundtrip(x)
        elif step[0] == "pink":
            x = add_noise(x, fs, step[1], rng)
            info["target_snr_db"] = step[1]
        elif step[0] == "loss":
            x, frac = packet_loss(x, fs, step[1], rng)
            info["frames_dropped_frac"] = round(frac, 4)
    peak = float(np.max(np.abs(x))) if len(x) else 0.0
    if peak > 0.99:                      # avoid clipping after noise; level, not SNR, changes
        x = x * (0.99 / peak)
    info.update(out_rate=fs, samples=int(len(x)))
    if condition.startswith(("noise",)):
        info["measured_snr_db"] = round(float(measured_snr(ref, x, fs)), 2)
    return encode_wav(x, fs), info


def noise_only_like(wav: bytes, key: str, snr_db: float = 5.0) -> bytes:
    """A clip with NO speech whose noise sits `snr_db` below the speech it replaces, sent
    through the phone chain. Used to test whether an energy gate can tell noise from speech."""
    x, fs = decode_wav(wav)
    rng = np.random.default_rng(seed_for(key, "noise_only"))
    n = pink_noise(len(x), rng)
    n *= np.sqrt(active_power(x, fs) / (10 ** (snr_db / 10.0)) /
                 (np.mean(n.astype(np.float64) ** 2) + 1e-12))
    y = g711_roundtrip(bandpass(resample(n.astype(np.float32), fs, 8000), 8000))
    return encode_wav(y, 8000)
