"""NeMo-compatible log-mel feature extraction for Nemotron 3.5 ASR PT-BR.

Implements the exact frontend the Ottema ONNX INT4 export was built with
(see ``audio_processor_config.json`` in ottema/nemotron-3.5-asr-ptbr-onnx-int4):

- 16 kHz mono, pre-emphasis 0.97, optional dither 1e-5
- STFT: n_fft 512, hop 160 (10 ms), Hann window of length 400 centred in 512
- 128 mel bins, Slaney scale, fmin 0, fmax 8000, power magnitude 2.0
- log(mel + 1e-10), ``center=True`` with reflect padding

Two entry points share one framing definition so streaming frames are
bit-identical to the offline path:

- :func:`compute_mel_offline` — whole utterance at once.
- :class:`StreamingMel` — incremental; same frames, produced as audio arrives.

Pure NumPy (no librosa/torch), so the feature code runs in the plain STT
venv. Reference implementation: ``nemotron-asr-webgpu`` ``src/shared.js``
(``buildMelFB``/``computeMelOffline``/``StreamingMel``).
"""
from __future__ import annotations

import numpy as np

SAMPLE_RATE = 16000
N_FFT = 512
HOP_LENGTH = 160
WIN_LENGTH = 400
N_MELS = 128
FMIN = 0.0
FMAX = 8000.0
PREEMPHASIS = 0.97
DITHER = 1e-5
LOG_ZERO_GUARD = 1e-10
MAG_POWER = 2.0

# Streaming encoder contract (fixed by the Ottema INT4 export):
# 56 new mel frames per encoder step (560 ms) + 9 cache frames = 65 input frames.
NEW_FRAMES = 56
CACHE_FRAMES = 9
ENC_IN_FRAMES = NEW_FRAMES + CACHE_FRAMES


def _hz_to_mel(hz: np.ndarray) -> np.ndarray:
    """Slaney mel scale (librosa-compatible)."""
    fsp = 200.0 / 3.0
    mel = hz / fsp
    min_log_hz = 1000.0
    min_log_mel = min_log_hz / fsp
    logstep = np.log(6.4) / 27.0
    above = hz >= min_log_hz
    safe = np.where(above, np.maximum(hz, min_log_hz) / min_log_hz, 1.0)
    mel = np.where(above, min_log_mel + np.log(safe) / logstep, mel)
    return mel


def _mel_to_hz(mel: np.ndarray) -> np.ndarray:
    fsp = 200.0 / 3.0
    hz = fsp * mel
    min_log_hz = 1000.0
    min_log_mel = min_log_hz / fsp
    logstep = np.log(6.4) / 27.0
    above = mel >= min_log_mel
    hz = np.where(above, min_log_hz * np.exp(logstep * (mel - min_log_mel)), hz)
    return hz


def build_mel_filterbank(
    n_fft: int = N_FFT,
    n_mels: int = N_MELS,
    sample_rate: int = SAMPLE_RATE,
    fmin: float = FMIN,
    fmax: float = FMAX,
) -> np.ndarray:
    """Slaney-normalised triangular mel filterbank, shape ``(n_mels, n_fft//2+1)``."""
    n_bins = n_fft // 2 + 1
    fft_freqs = np.arange(n_bins, dtype=np.float64) * sample_rate / n_fft
    mel_min = _hz_to_mel(np.array([fmin], dtype=np.float64))[0]
    mel_max = _hz_to_mel(np.array([fmax], dtype=np.float64))[0]
    mel_points = np.linspace(mel_min, mel_max, n_mels + 2)
    hz_points = _mel_to_hz(mel_points)
    fb = np.zeros((n_mels, n_bins), dtype=np.float64)
    for m in range(n_mels):
        lo, ce, hi = hz_points[m], hz_points[m + 1], hz_points[m + 2]
        enorm = 2.0 / (hi - lo)
        left = (fft_freqs - lo) / (ce - lo)
        right = (hi - fft_freqs) / (hi - ce)
        fb[m] = np.minimum(left, right) * enorm
    fb[fb < 0] = 0.0
    return fb


def build_window(n_fft: int = N_FFT, win_length: int = WIN_LENGTH) -> np.ndarray:
    """Hann window of ``win_length`` centred inside ``n_fft`` (NeMo default)."""
    window = np.zeros(n_fft, dtype=np.float64)
    offset = (n_fft - win_length) // 2
    n = np.arange(win_length, dtype=np.float64)
    window[offset : offset + win_length] = 0.5 - 0.5 * np.cos(2.0 * np.pi * n / win_length)
    return window


def _reflect_index(i: int, n: int) -> int:
    if n == 1:
        return 0
    while i < 0 or i >= n:
        if i < 0:
            i = -i
        if i >= n:
            i = 2 * n - 2 - i
    return i


def _reflect_pad(signal: np.ndarray, pad: int) -> np.ndarray:
    """Reflect-pad both sides by ``pad`` samples (``center=True`` framing)."""
    n = signal.shape[0]
    if n == 0:
        return signal.copy()
    idx = np.array([_reflect_index(i - pad, n) for i in range(n + 2 * pad)])
    return signal[idx]


def _preemphasis(signal: np.ndarray, prev: float = 0.0) -> tuple[np.ndarray, float]:
    out = np.empty_like(signal, dtype=np.float64)
    if signal.shape[0]:
        out[0] = signal[0] - PREEMPHASIS * prev
        if signal.shape[0] > 1:
            out[1:] = signal[1:] - PREEMPHASIS * signal[:-1]
    last = float(signal[-1]) if signal.shape[0] else prev
    return out, last


class MelExtractor:
    """Shared mel filterbank + window; stateless frame computation."""

    def __init__(
        self,
        n_fft: int = N_FFT,
        hop_length: int = HOP_LENGTH,
        win_length: int = WIN_LENGTH,
        n_mels: int = N_MELS,
        sample_rate: int = SAMPLE_RATE,
        fmin: float = FMIN,
        fmax: float = FMAX,
    ):
        self.n_fft = n_fft
        self.hop_length = hop_length
        self.win_length = win_length
        self.n_mels = n_mels
        self.sample_rate = sample_rate
        self.filterbank = build_mel_filterbank(n_fft, n_mels, sample_rate, fmin, fmax)
        self.window = build_window(n_fft, win_length)

    def frame_count(self, num_samples: int) -> int:
        """Number of mel frames for an utterance (``center=True`` framing)."""
        if num_samples <= 0:
            return 0
        return 1 + num_samples // self.hop_length

    def frame(self, padded: np.ndarray, offset: int) -> np.ndarray:
        """One log-mel frame from ``padded`` (already reflect-padded) at ``offset``."""
        seg = padded[offset : offset + self.n_fft] * self.window
        spectrum = np.fft.rfft(seg, n=self.n_fft)
        # mag_power 2.0: |X|^2 power spectrum.
        power = spectrum.real ** 2 + spectrum.imag ** 2
        mel = self.filterbank @ power
        return np.log(mel + LOG_ZERO_GUARD).astype(np.float32)


def compute_mel_offline(
    audio: np.ndarray,
    extractor: MelExtractor | None = None,
    *,
    dither: float = 0.0,
    rng: np.random.Generator | None = None,
) -> np.ndarray:
    """Log-mel features for a whole utterance, shape ``(frames, 128)`` float32.

    ``audio`` is float32 mono PCM at 16 kHz in [-1, 1]. ``dither`` adds
    NeMo's 1e-5 dither noise; keep 0.0 for deterministic tests.
    """
    ext = extractor or MelExtractor()
    x = np.asarray(audio, dtype=np.float64).reshape(-1)
    if x.shape[0] == 0:
        return np.zeros((0, ext.n_mels), dtype=np.float32)
    if dither:
        gen = rng or np.random.default_rng()
        x = x + gen.normal(0.0, dither, size=x.shape)
    y, _ = _preemphasis(x)
    pad = ext.n_fft // 2
    padded = _reflect_pad(y, pad)
    n_frames = ext.frame_count(x.shape[0])
    out = np.empty((n_frames, ext.n_mels), dtype=np.float32)
    for f in range(n_frames):
        out[f] = ext.frame(padded, f * ext.hop_length)
    return out


class StreamingMel:
    """Incremental log-mel with frames identical to :func:`compute_mel_offline`.

    Feed 16 kHz float32 PCM via :meth:`push`; call :meth:`flush` at end of
    utterance to emit the final frames (trailing reflect pad). Frames are
    only emitted once the leading reflect pad is known (first 257 samples).
    """

    def __init__(self, extractor: MelExtractor | None = None):
        self.ext = extractor or MelExtractor()
        self._prev = 0.0
        self._started = False
        self._buf = np.zeros(0, dtype=np.float64)  # pre-emphasised samples
        self._buf_start = 0  # absolute padded-coordinate offset of _buf[0]
        self._next_frame = 0  # absolute frame index to emit next
        self._prefix: list[float] = []  # first samples, until head pad is known
        self._total_samples = 0
        self._tail = np.zeros(0, dtype=np.float64)  # rolling last 257 samples
        self._flushed = False

    def _head_pad(self) -> np.ndarray:
        """Leading 256 reflect samples from the first 257 signal samples."""
        first = np.asarray(self._prefix, dtype=np.float64)
        n = first.shape[0]
        idx = np.array([_reflect_index(i - 256, n) for i in range(256)])
        return first[idx]

    def _drain(self) -> list[np.ndarray]:
        """Emit every frame fully present in the buffer; compact afterwards."""
        frames: list[np.ndarray] = []
        hop = self.ext.hop_length
        while self._buf.shape[0] - (self._next_frame * hop - self._buf_start) >= self.ext.n_fft:
            rel = self._next_frame * hop - self._buf_start
            frames.append(self.ext.frame(self._buf, rel))
            self._next_frame += 1
        # Drop samples before the next frame start; keep the buffer small.
        keep_from = self._next_frame * hop - self._buf_start
        if keep_from > 0:
            self._buf = self._buf[keep_from:]
            self._buf_start += keep_from
        return frames

    def push(self, audio: np.ndarray) -> list[np.ndarray]:
        """Feed PCM chunk; returns newly completed mel frames (possibly empty)."""
        if self._flushed:
            raise RuntimeError('StreamingMel já finalizado; crie uma nova instância por utterance')
        x = np.asarray(audio, dtype=np.float64).reshape(-1)
        if x.shape[0] == 0:
            return []
        y, self._prev = _preemphasis(x, self._prev)
        self._total_samples += int(x.shape[0])
        self._tail = np.concatenate((self._tail, y))[-257:]
        if not self._started:
            self._prefix.extend(y.tolist())
            if len(self._prefix) < 257:
                return []
            head = self._head_pad()
            self._buf = np.concatenate((head, np.asarray(self._prefix, dtype=np.float64)))
            self._buf_start = 0
            self._prefix = []
            self._started = True
        else:
            self._buf = np.concatenate((self._buf, y))
        return self._drain()

    def flush(self) -> list[np.ndarray]:
        """End of utterance: append trailing reflect pad and emit final frames."""
        if self._flushed:
            return []
        self._flushed = True
        if self._total_samples == 0:
            return []
        if not self._started:
            # Utterance shorter than 257 samples: fall back to offline framing.
            first = np.asarray(self._prefix, dtype=np.float64)
            padded = _reflect_pad(first, self.ext.n_fft // 2)
            n_frames = self.ext.frame_count(first.shape[0])
            return [self.ext.frame(padded, f * self.ext.hop_length) for f in range(n_frames)]
        tail = np.asarray(self._tail, dtype=np.float64)
        n = tail.shape[0]
        idx = np.array([_reflect_index(n + k, n) for k in range(256)])
        tail_pad = tail[idx]
        self._buf = np.concatenate((self._buf, tail_pad))
        frames: list[np.ndarray] = []
        expected = self.ext.frame_count(self._total_samples)
        hop = self.ext.hop_length
        while self._next_frame < expected:
            rel = self._next_frame * hop - self._buf_start
            frames.append(self.ext.frame(self._buf, rel))
            self._next_frame += 1
        return frames
