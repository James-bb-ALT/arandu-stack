"""Ottema Nemotron 3.5 ASR PT-BR backend (ONNX Runtime, CPU-only, streaming).

Runs the fine-tuned PT-BR checkpoint exported by Ottema AI as ONNX INT4
(``ottema/nemotron-3.5-asr-ptbr-onnx-int4``) directly with ONNX Runtime's
``CPUExecutionProvider`` — no NeMo, no GPU, no Sherpa-ONNX, no network at
inference time. The export follows the cache-aware streaming contract of
``nemotron-asr-webgpu`` (encoder / decoder / joint ONNX graphs + ``vocab.txt``),
which is **not** the Sherpa-ONNX transducer package layout; do not feed these
files to Sherpa-ONNX.

Contract (validated against the published artifacts, revision
``ba78e807768c2e134594f83e505dbf6d089384aa``):

- Encoder: ``audio_signal [1, 65, 128]`` log-mel, ``length [1]`` (= 9 +
  valid new frames), ``cache_last_channel [1, 24, 56, 1024]``,
  ``cache_last_time [1, 24, 1024, 8]``, ``cache_last_channel_len [1]``,
  ``lang_id [1]`` (pt-BR = **12**). Outputs ``outputs [1, 7, 1024]``,
  ``encoded_lengths [1]``, ``cache_*_next``. INT4 encoder (MatMulNBits,
  block 32, symmetric); decoder/joint FP32.
- Decoder: LSTM 2x640, ``targets [1, 1]`` int64, ``h_in``/``c_in``
  ``[2, 1, 640]`` -> ``decoder_output [1, 640, 1]``, ``h_out``/``c_out``.
- Joint: ``encoder_output [1, 1, 1024]`` + ``decoder_output [1, 1, 640]``
  -> ``joint_output [1, 1, 1, 13088]``; greedy argmax, blank = 13087,
  at most 10 symbols per encoder frame.
- Fixed chunk: **560 ms** (56 new mel frames + 9 cache frames). Other chunk
  sizes are NOT supported by this artifact; they require a fresh export from
  the ``.nemo`` checkpoint via the Sherpa-ONNX exporter
  (see ``nemotron_ptbr_export.py``) and must never be simulated.

Language is permanently locked to pt-BR (``lang_id`` 12). Any other language,
``auto`` or translation request raises :class:`ValueError`.

AVX-512: supported automatically, not optionally. The official ONNX Runtime
wheel dispatches MLAS kernels by CPUID at runtime (see
``nemotron_ptbr_cpu.py``): AVX-512F/BW/DQ/VL + VNNI hosts use the AVX-512
QNBit GEMM for the INT4 ``MatMulNBits`` encoder, AVX2-only hosts (the
i5-6500T) use the AVX2 kernels from the same binary. ``cpu_features``
accepts only ``'auto'`` — AVX-512 cannot be forced, and must never be
required at load time. Detection is logged at load and exposed in
:meth:`NemotronPtbrBackend.health`.

Genuine cache-aware streaming: encoder cache and RNNT decoder state persist
across chunks within one utterance and reset between utterances; the model
stays resident (``RESIDENT`` policy in the Wyoming server) and is warmed up
once at load. No model reload between requests.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import logging
import os
from pathlib import Path
import threading
import time
from typing import Any

import numpy as np

from nemotron_ptbr_cpu import (
    describe_cpu_features,
    detect_cpu_features,
    has_avx512,
    mlas_dispatch_tier,
    read_cpu_model,
    validate_cpu_features,
)
from nemotron_ptbr_features import (
    CACHE_FRAMES,
    ENC_IN_FRAMES,
    NEW_FRAMES,
    MelExtractor,
    StreamingMel,
    compute_mel_offline,
)
from stt_errors import AranduRuntimeUnavailableError, AranduStructuredError

MODEL_ID = 'nemotron_ptbr_int4'
REPO_ID = 'ottema/nemotron-3.5-asr-ptbr-onnx-int4'
REVISION = 'ba78e807768c2e134594f83e505dbf6d089384aa'
LICENSE = 'OpenMDW-1.1'

# Fixed by the exported model: pt-BR language id (see Ottema README).
LANG_ID_PT_BR = 12
FIXED_LANGUAGE = 'pt-BR'

VOCAB_SIZE = 13088
BLANK_ID = 13087
MAX_SYMBOLS_PER_FRAME = 10
LAYERS = 24
D_MODEL = 1024
DEC_LAYERS = 2
DEC_HID = 640
SAMPLE_RATE = 16000

# Only chunk size the INT4 artifact supports. See module docstring.
SUPPORTED_CHUNK_MS = (560,)
DEFAULT_CHUNK_MS = 560

REQUIRED_FILES = (
    'encoder.onnx',
    'encoder.onnx.data',
    'decoder.onnx',
    'decoder.onnx.data',
    'joint.onnx',
    'joint.onnx.data',
    'vocab.txt',
)

# External-data files are memory-mapped by ONNX Runtime; require them to be
# real weights, not an empty or truncated download.
MIN_DATA_BYTES = {'encoder.onnx.data': 100_000_000, 'decoder.onnx.data': 1_000_000, 'joint.onnx.data': 1_000_000}

DEFAULT_MEMORY_LIMIT_MB = 2048


def validate_fixed_language(language: str | None) -> str:
    """Enforce fixed pt-BR conditioning; reject anything else (incl. auto)."""
    if language is None:
        return FIXED_LANGUAGE
    if not isinstance(language, str):
        raise ValueError('Idioma deve ser string')
    norm = language.strip().lower().replace('_', '-')
    if norm in ('pt-br', 'pt'):
        return FIXED_LANGUAGE
    raise ValueError(
        f"Idioma fixo em pt-BR para Nemotron PT-BR; '{language}' não é permitido "
        "(sem 'auto', sem tradução, sem outros idiomas)."
    )


def detokenize(token_ids: list[int], vocab: list[str]) -> str:
    """Join SentencePiece pieces, map ``▁`` to space, strip language tag."""
    text = ''.join(vocab[t] if 0 <= t < len(vocab) else '' for t in token_ids)
    text = text.replace('\u2581', ' ')
    # Trailing <xx-XX> language tag emitted in auto mode; fixed pt-BR should
    # not produce one, but strip defensively (never leak the tag to clients).
    import re

    text = re.sub(r'\s*<[a-z]{2}-[A-Za-z]{2,3}>\s*$', '', text)
    return text.strip()


@dataclass
class NemotronPtbrStreamSession:
    """Per-utterance streaming state (encoder cache + RNNT decoder state)."""

    chunk_ms: int = DEFAULT_CHUNK_MS
    language: str = FIXED_LANGUAGE
    emitted: list[int] = field(default_factory=list)
    total_samples: int = 0
    chunks_processed: int = 0
    inference_ms: float = 0.0
    first_partial_ms: float | None = None
    finished: bool = False

    # Encoder cache (populated by the backend on first step).
    cache_channel: Any = None
    cache_time: Any = None
    cache_channel_len: int = 0
    # RNNT decoder state.
    dec_hidden: Any = None
    dec_cell: Any = None
    dec_output: Any = None
    # Pending mel frames not yet forming a full 56-frame block.
    mel_frames: list = field(default_factory=list)
    # Last 9 mel frames already fed to the encoder (cache overlap for next block).
    cache_frames: list = field(default_factory=list)
    mel_stream: Any = None


class NemotronPtbrBackend:
    """ONNX Runtime backend for Ottema Nemotron 3.5 ASR PT-BR INT4."""

    def __init__(
        self,
        model_dir,
        threads: int = 2,
        chunk_ms: int = DEFAULT_CHUNK_MS,
        language: str | None = None,
        memory_limit_mb: int | None = DEFAULT_MEMORY_LIMIT_MB,
        cpu_features: str | None = None,
    ):
        self.model_dir = Path(model_dir)
        self.threads = max(1, min(4, int(threads)))
        # AVX-512: only 'auto' exists. ONNX Runtime's MLAS dispatches
        # AVX2/AVX-512 by CPUID at runtime (see nemotron_ptbr_cpu.py); there
        # is no switch to force AVX-512, and a forced tier would break the
        # AVX2-only i5-6500T. Env override mirrors the chunk_ms pattern.
        env_cpu_features = os.environ.get('ARANDU_NEMOTRON_PTBR_CPU_FEATURES')
        self.cpu_features_mode = validate_cpu_features(
            env_cpu_features if env_cpu_features is not None else cpu_features
        )
        self.cpu_features = detect_cpu_features()
        self.cpu_model = read_cpu_model()
        self.mlas_dispatch = mlas_dispatch_tier(self.cpu_features)
        self.onnxruntime_version: str | None = None
        chunk = int(os.environ.get('ARANDU_NEMOTRON_PTBR_CHUNK_MS', chunk_ms or DEFAULT_CHUNK_MS))
        if chunk not in SUPPORTED_CHUNK_MS:
            raise ValueError(
                f'Chunk {chunk} ms não suportado pelo artefato INT4 da Ottema '
                f'(suportado: {SUPPORTED_CHUNK_MS}); outros tamanhos exigem '
                're-exportação via Sherpa-ONNX (ver nemotron_ptbr_export.py).'
            )
        self.chunk_ms = chunk
        self.language = validate_fixed_language(language)
        self.memory_limit_mb = memory_limit_mb
        self._lock = threading.Lock()
        self._sessions: dict[str, Any] = {}
        self._vocab: list[str] | None = None
        self._extractor = MelExtractor()
        self._loaded = False
        self.load_ms = 0.0
        self.warmup_ms = 0.0
        self.last_inference_ms = 0.0
        self.last_rss_mb = 0.0
        self.last_metrics: dict[str, Any] = {}

    # -- validation -----------------------------------------------------
    def _validate_model_dir(self) -> None:
        missing = [f for f in REQUIRED_FILES if not (self.model_dir / f).is_file()]
        if missing:
            raise FileNotFoundError(f'Arquivos do modelo Nemotron PT-BR ausentes em {self.model_dir}: {", ".join(missing)}')
        for name, minimum in MIN_DATA_BYTES.items():
            size = (self.model_dir / name).stat().st_size
            if size < minimum:
                raise ValueError(f'Arquivo de modelo truncado ou corrompido: {name} ({size} bytes)')

    def _load_vocab(self) -> list[str]:
        text = (self.model_dir / 'vocab.txt').read_text(encoding='utf-8')
        vocab = text.split('\n')
        if len(vocab) < VOCAB_SIZE:
            raise ValueError(f'vocab.txt incompleto: {len(vocab)} entradas, esperado >= {VOCAB_SIZE}')
        return vocab

    # -- lifecycle ------------------------------------------------------
    def load(self) -> 'NemotronPtbrBackend':
        """Create ONNX Runtime CPU sessions and warm up once; model stays resident."""
        self._validate_model_dir()
        try:
            import onnxruntime as ort
        except ImportError as exc:
            raise AranduRuntimeUnavailableError(
                f'ONNX Runtime indisponível para Nemotron PT-BR: {exc}', stage='load'
            ) from exc
        self._vocab = self._load_vocab()
        self.onnxruntime_version = getattr(ort, '__version__', None)
        logging.getLogger(__name__).info(
            'Nemotron PT-BR: ONNX Runtime %s | %s',
            self.onnxruntime_version,
            describe_cpu_features(self.cpu_features, self.cpu_model),
        )
        options = ort.SessionOptions()
        options.intra_op_num_threads = self.threads
        options.inter_op_num_threads = 1
        options.enable_cpu_mem_arena = False
        options.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        providers = ['CPUExecutionProvider']
        start = time.perf_counter()
        try:
            self._sessions = {
                name: ort.InferenceSession(
                    str(self.model_dir / f'{name}.onnx'), sess_options=options, providers=providers
                )
                for name in ('encoder', 'decoder', 'joint')
            }
        except Exception as exc:
            raise AranduStructuredError('MODEL_LOAD_FAILED', f'Falha ao criar sessões ONNX Nemotron PT-BR: {exc}', stage='load') from exc
        self.load_ms = (time.perf_counter() - start) * 1000
        self._loaded = True
        self.warmup_ms = self._warmup()
        self.last_rss_mb = self._process_rss_mb()
        return self

    def _process_rss_mb(self) -> float:
        try:
            import psutil

            rss = psutil.Process(os.getpid()).memory_info().rss / 1_048_576
        except Exception:
            try:
                import resource

                rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0
            except Exception:
                return self.last_rss_mb
        self.last_rss_mb = round(float(rss), 2)
        return self.last_rss_mb

    def _check_memory(self) -> None:
        rss = self._process_rss_mb()
        if self.memory_limit_mb and rss > self.memory_limit_mb:
            raise MemoryError(
                f'RSS Nemotron PT-BR ({rss:.0f} MiB) excedeu o limite ({self.memory_limit_mb} MiB)'
            )

    def _new_state(self) -> NemotronPtbrStreamSession:
        session = NemotronPtbrStreamSession(chunk_ms=self.chunk_ms, language=self.language)
        session.cache_channel = np.zeros((1, LAYERS, 56, D_MODEL), dtype=np.float32)
        session.cache_time = np.zeros((1, LAYERS, D_MODEL, 8), dtype=np.float32)
        session.cache_channel_len = 0
        session.dec_hidden = np.zeros((DEC_LAYERS, 1, DEC_HID), dtype=np.float32)
        session.dec_cell = np.zeros((DEC_LAYERS, 1, DEC_HID), dtype=np.float32)
        session.dec_output = None
        session.mel_stream = StreamingMel(self._extractor)
        self._decoder_step(session, BLANK_ID)  # prime decoder state with blank
        return session

    def _warmup(self) -> float:
        """One silent encoder step + decoder prime so first request is not cold."""
        start = time.perf_counter()
        session = self._new_state()
        self._encoder_step(session, np.zeros((ENC_IN_FRAMES, 128), dtype=np.float32), NEW_FRAMES)
        return (time.perf_counter() - start) * 1000

    # -- core RNNT step ---------------------------------------------------
    def _decoder_step(self, session: NemotronPtbrStreamSession, token: int) -> None:
        out = self._sessions['decoder'].run(
            None,
            {
                'targets': np.array([[token]], dtype=np.int64),
                'h_in': session.dec_hidden,
                'c_in': session.dec_cell,
            },
        )
        session.dec_output = out[0]  # [1, 640, 1]
        session.dec_hidden = out[1]
        session.dec_cell = out[2]

    def _joint_argmax(self, session: NemotronPtbrStreamSession, enc_frame: np.ndarray) -> int:
        out = self._sessions['joint'].run(
            None,
            {
                'encoder_output': np.asarray(enc_frame, dtype=np.float32).reshape(1, 1, D_MODEL),
                'decoder_output': np.asarray(session.dec_output, dtype=np.float32).reshape(1, 1, DEC_HID),
            },
        )
        return int(np.argmax(out[0][0, 0, 0]))

    def _encoder_step(
        self, session: NemotronPtbrStreamSession, mel_window: np.ndarray, valid_new: int
    ) -> None:
        """Run one cache-aware encoder step and greedy-decode its frames."""
        out = self._sessions['encoder'].run(
            None,
            {
                'audio_signal': np.asarray(mel_window, dtype=np.float32).reshape(1, ENC_IN_FRAMES, 128),
                'length': np.array([CACHE_FRAMES + valid_new], dtype=np.int64),
                'cache_last_channel': session.cache_channel,
                'cache_last_time': session.cache_time,
                'cache_last_channel_len': np.array([session.cache_channel_len], dtype=np.int64),
                'lang_id': np.array([LANG_ID_PT_BR], dtype=np.int64),
            },
        )
        enc = out[0]  # [1, T, 1024]
        enc_len = int(out[1][0])
        session.cache_channel = out[2]
        session.cache_time = out[3]
        session.cache_channel_len = int(out[4][0])
        for t in range(enc_len):
            symbols = 0
            while symbols < MAX_SYMBOLS_PER_FRAME:
                token = self._joint_argmax(session, enc[0, t])
                if token == BLANK_ID:
                    break
                session.emitted.append(token)
                self._decoder_step(session, token)
                symbols += 1

    def _feed_mel_frames(self, session: NemotronPtbrStreamSession, frames: list[np.ndarray]) -> None:
        """Consume complete 56-frame blocks through the encoder (streaming)."""
        session.mel_frames.extend(frames)
        while len(session.mel_frames) >= NEW_FRAMES:
            block = session.mel_frames[:NEW_FRAMES]
            window = np.zeros((ENC_IN_FRAMES, 128), dtype=np.float32)
            # Window = 9 cache frames (tail of previous block) + 56 new frames.
            if session.cache_frames:
                window[: len(session.cache_frames)] = np.stack(session.cache_frames)
            window[CACHE_FRAMES:] = np.stack(block)
            del session.mel_frames[:NEW_FRAMES]
            session.cache_frames = list(block[-CACHE_FRAMES:])
            t0 = time.perf_counter()
            self._encoder_step(session, window, NEW_FRAMES)
            session.inference_ms += (time.perf_counter() - t0) * 1000
            session.chunks_processed += 1
            if session.first_partial_ms is None and session.emitted:
                session.first_partial_ms = session.inference_ms

    # -- public API -------------------------------------------------------
    def partial_text(self, session: NemotronPtbrStreamSession) -> str:
        if self._vocab is None:
            return ''
        return detokenize(session.emitted, self._vocab)

    def create_stream(self, language: str | None = None) -> NemotronPtbrStreamSession:
        if not self._loaded:
            self.load()
        validate_fixed_language(language if language is not None else self.language)
        return self._new_state()

    def feed_chunk(self, session: NemotronPtbrStreamSession, audio: Any) -> dict[str, Any]:
        """Feed 16 kHz float32 PCM; returns the current partial transcript."""
        if session.finished:
            raise RuntimeError('Stream Nemotron PT-BR já finalizado')
        arr = np.asarray(audio, dtype=np.float32).reshape(-1)
        if arr.size == 0:
            return {'partial_text': self.partial_text(session), 'buffered_samples': session.total_samples}
        with self._lock:
            t0 = time.perf_counter()
            frames = session.mel_stream.push(arr)
            session.total_samples += int(arr.size)
            self._feed_mel_frames(session, frames)
            return {
                'partial_text': self.partial_text(session),
                'buffered_samples': session.total_samples,
                'chunks_processed': session.chunks_processed,
                'inference_ms': round(session.inference_ms, 3),
                'first_partial_ms': session.first_partial_ms,
                'feed_ms': round((time.perf_counter() - t0) * 1000, 3),
            }

    def finish_stream(self, session: NemotronPtbrStreamSession) -> dict[str, Any]:
        """Flush remaining audio, run the final partial encoder block, reset state."""
        if session.finished:
            return {'text': self.partial_text(session), 'inference_ms': round(session.inference_ms, 3)}
        with self._lock:
            t0 = time.perf_counter()
            tail_frames = session.mel_stream.flush()
            session.mel_frames.extend(tail_frames)
            # Final partial block (may be < 56 new frames): zero-pad the window.
            if session.mel_frames:
                valid_new = len(session.mel_frames)
                window = np.zeros((ENC_IN_FRAMES, 128), dtype=np.float32)
                if session.cache_frames:
                    window[: len(session.cache_frames)] = np.stack(session.cache_frames)
                window[CACHE_FRAMES : CACHE_FRAMES + valid_new] = np.stack(session.mel_frames)
                self._encoder_step(session, window, valid_new)
                session.chunks_processed += 1
            session.mel_frames.clear()
            session.finished = True
            total_ms = (time.perf_counter() - t0) * 1000
            self.last_inference_ms = session.inference_ms
            self._check_memory()
            return {
                'text': self.partial_text(session),
                'inference_ms': round(session.inference_ms, 3),
                'finalize_ms': round(total_ms, 3),
                'chunks_processed': session.chunks_processed,
                'first_partial_ms': session.first_partial_ms,
                'rss_mb': self.last_rss_mb,
            }

    def recognize(self, audio: Any, language: str | None = None) -> tuple[str, float]:
        """Transcribe a full utterance (16 kHz float32 mono) via the streaming state machine."""
        validate_fixed_language(language if language is not None else self.language)
        if not self._loaded:
            self.load()  # lazy load keeps the Wyoming LAZY policy working
        arr = np.asarray(audio, dtype=np.float32).reshape(-1)
        if arr.size == 0 or not np.any(arr):
            return '', 0.0
        started = time.perf_counter()
        frames = compute_mel_offline(arr, self._extractor)
        with self._lock:
            # Session creation + inference are atomic: no interleaving with
            # other requests sharing the ONNX sessions.
            session = self._new_state()
            # Feed in 56-frame blocks exactly like the live path (cache-aware).
            for base in range(0, len(frames), NEW_FRAMES):
                block = frames[base : base + NEW_FRAMES]
                window = np.zeros((ENC_IN_FRAMES, 128), dtype=np.float32)
                if base > 0:
                    window[:CACHE_FRAMES] = frames[base - CACHE_FRAMES : base]
                window[CACHE_FRAMES : CACHE_FRAMES + len(block)] = block
                self._encoder_step(session, window, len(block))
                session.chunks_processed += 1
        inference_ms = (time.perf_counter() - started) * 1000
        self.last_inference_ms = inference_ms
        self._check_memory()
        audio_s = max(arr.size / SAMPLE_RATE, 1e-6)
        self.last_metrics = {
            'inference_ms': round(inference_ms, 3),
            'audio_s': round(audio_s, 3),
            'realtime_factor': round((inference_ms / 1000.0) / audio_s, 3),
            'chunks_processed': session.chunks_processed,
            'rss_mb': self.last_rss_mb,
        }
        return self.partial_text(session), inference_ms

    def health(self) -> dict[str, Any]:
        return {
            'ok': self._loaded,
            'model': MODEL_ID,
            'repo': REPO_ID,
            'revision': REVISION,
            'language': FIXED_LANGUAGE,
            'language_fixed': True,
            'chunk_ms': self.chunk_ms,
            'streaming': 'cache_aware',
            'runtime': 'onnxruntime-cpu',
            'onnxruntime_version': self.onnxruntime_version,
            'cpu_model': self.cpu_model,
            'cpu_features': dict(self.cpu_features),
            'cpu_features_mode': self.cpu_features_mode,
            'avx512': has_avx512(self.cpu_features),
            'mlas_dispatch': dict(self.mlas_dispatch),
            'threads': self.threads,
            'load_ms': round(self.load_ms, 3),
            'warmup_ms': round(self.warmup_ms, 3),
            'rss_mb': self.last_rss_mb,
            'memory_limit_mb': self.memory_limit_mb,
        }

    def close(self) -> None:
        with self._lock:
            self._sessions.clear()
            self._vocab = None
            self._loaded = False
