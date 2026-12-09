#!/usr/bin/env python3
"""Benchmark harness for Arandu STT backends (Nemotron PT-BR focus).

Compares configured backends on the SAME audio samples under equivalent
conditions and records only measured values — never estimates. Backends whose
model is not installed (or whose runtime is missing) are skipped with a
reason; the run still produces a JSON/CSV report.

Metrics per sample: WER (raw + normalized), CER (normalized), exact match
(after normalization), inference ms, RTF, first-partial ms (streaming API,
when the backend exposes it), end-of-speech-to-final ms (finalize step),
chunks processed, peak RSS. Per backend: P50/P95/P99 latency, mean RTF,
startup (load) ms, steady-state RSS, silence hallucination check.

Sample list format (TSV, no header)::

    <wav path>\\t<reference transcript>

WAVs must be 16 kHz mono (int16 or float32). FLEURS pt-BR test samples can be
prepared with::

    python3 - <<'EOF'
    # download data/pt_br/test.tsv + data/pt_br/audio/test.tar.gz from
    # google/fleurs, extract, and emit samples.tsv (file, reference)
    EOF

Usage::

    python3 nemotron_bench.py --samples samples.tsv --backends nemotron_ptbr_int4 orukeet_int8 \\
        --models-root /data/models --out results.json
    python3 nemotron_bench.py --samples samples.tsv --backends nemotron_ptbr_int4 \\
        --threads 1 2 4 --out results.json   # thread sweep for one backend

Notes
-----
- CPU temperature / throttling: read from /sys/class/thermal when available,
  otherwise recorded as null (never estimated).
- VAD endpointing latency is NOT measured here (no VAD in this harness);
  end-of-speech latency is the finalize step of the streaming API.
- Run on the target hardware (mini PC i5-6500T) for production numbers;
  results carry the measured host description (CPU model, cores, RAM).
"""
from __future__ import annotations

import argparse
import csv
import json
import platform
import re
import statistics
import subprocess
import sys
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))

try:
    from rapidfuzz.distance import Levenshtein
except ImportError:  # fallback: stdlib difflib-free Levenshtein
    Levenshtein = None


def _levenshtein(a: list[str] | str, b: list[str] | str) -> int:
    if Levenshtein is not None:
        return int(Levenshtein.distance(a, b))
    if isinstance(a, str):
        a, b = list(a), list(b)
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (0 if ca == cb else 1)))
        prev = cur
    return prev[-1]


def normalize(text: str) -> str:
    text = text.casefold()
    text = re.sub(r'[^\w\s]', ' ', text, flags=re.UNICODE)
    return ' '.join(text.split())


def wer_cer(reference: str, hypothesis: str) -> dict[str, float]:
    ref_n, hyp_n = normalize(reference), normalize(hypothesis)
    ref_w, hyp_w = ref_n.split(), hyp_n.split()
    wer = _levenshtein(ref_w, hyp_w) / max(1, len(ref_w))
    cer = _levenshtein(ref_n, hyp_n) / max(1, len(ref_n))
    ref_raw, hyp_raw = reference.split(), hypothesis.split()
    wer_raw = _levenshtein(ref_raw, hyp_raw) / max(1, len(ref_raw))
    return {'wer': round(wer, 4), 'wer_raw': round(wer_raw, 4), 'cer': round(cer, 4),
            'exact_match': ref_n == hyp_n}


def read_wav(path: Path) -> tuple[int, np.ndarray]:
    """16 kHz mono PCM as float32 in [-1, 1]; supports int16/float32 WAV."""
    from scipy.io import wavfile

    sr, data = wavfile.read(str(path))
    audio = np.asarray(data)
    if audio.ndim > 1:
        audio = audio[:, 0]
    if np.issubdtype(audio.dtype, np.integer):
        audio = audio.astype(np.float32) / 32768.0
    else:
        audio = audio.astype(np.float32)
    return int(sr), np.clip(audio, -1.0, 1.0)


def host_info() -> dict:
    info: dict = {'platform': platform.platform(), 'python': platform.python_version(),
                  'cpu_count': __import__('os').cpu_count()}
    try:
        with open('/proc/cpuinfo', encoding='utf-8') as fh:
            for line in fh:
                if line.startswith('model name'):
                    info['cpu_model'] = line.split(':', 1)[1].strip()
                    break
    except OSError:
        pass
    try:
        with open('/proc/meminfo', encoding='utf-8') as fh:
            for line in fh:
                if line.startswith('MemTotal'):
                    info['mem_total_kib'] = int(line.split()[1])
                    break
    except OSError:
        pass
    try:
        flags = open('/proc/cpuinfo', encoding='utf-8').read()
        info['cpu_flags'] = {f: (f in flags) for f in ('avx2', 'avx512f', 'avx_vnni', 'vnni', 'fma')}
    except OSError:
        pass
    temps: dict[str, float | None] = {}
    thermal = Path('/sys/class/thermal')
    if thermal.is_dir():
        for zone in sorted(thermal.glob('thermal_zone*')):
            try:
                temps[zone.name] = int((zone / 'temp').read_text().strip()) / 1000.0
            except (OSError, ValueError):
                pass
    info['thermal_c'] = temps or None
    return info


def rss_mb() -> float | None:
    try:
        import psutil

        return round(psutil.Process().memory_info().rss / 1_048_576, 2)
    except Exception:
        try:
            import resource

            return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0, 2)
        except Exception:
            return None


def percentile(values: list[float], pct: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(pct / 100.0 * len(ordered))))
    return round(ordered[idx], 3)


def load_samples(tsv: Path) -> list[dict]:
    samples = []
    with tsv.open(encoding='utf-8') as fh:
        for line in fh:
            line = line.rstrip('\n')
            if not line or line.startswith('#'):
                continue
            path, _, ref = line.partition('\t')
            samples.append({'file': path, 'reference': ref.strip()})
    if not samples:
        raise ValueError(f'Nenhuma amostra em {tsv}')
    return samples


def bench_backend(model: str, models_root: Path, samples: list[dict], *,
                  threads: int, chunk_ms: int, repeats: int) -> dict:
    from backends import create_backend
    from model_catalog import CATALOG, describe, location

    result: dict = {'model': model, 'threads': threads, 'chunk_ms': chunk_ms,
                    'runtime': CATALOG[model]['runtime'], 'samples': [], 'skipped': None}
    try:
        info = describe(models_root, model)
    except Exception as exc:  # noqa: BLE001 - report, don't crash the run
        result['skipped'] = f'describe falhou: {exc}'
        return result
    if not info.get('installed'):
        result['skipped'] = f"modelo não instalado ({info.get('state')}: {info.get('error') or info.get('weights_status')})"
        return result
    if not info.get('runtime_available'):
        result['skipped'] = f"runtime indisponível: {info.get('runtime_note')}"
        return result
    model_dir = location(models_root, model)
    try:
        backend = create_backend(model, model_dir, threads, chunk_ms=chunk_ms)
    except Exception as exc:  # noqa: BLE001
        result['skipped'] = f'create_backend falhou: {exc}'
        return result
    t0 = time.perf_counter()
    try:
        backend.load()
    except Exception as exc:  # noqa: BLE001
        result['skipped'] = f'load falhou: {type(exc).__name__}: {exc}'
        return result
    result['load_ms'] = round((time.perf_counter() - t0) * 1000, 1)
    result['load_ms_backend'] = round(getattr(backend, 'load_ms', 0.0), 1)
    result['warmup_ms'] = round(getattr(backend, 'warmup_ms', 0.0), 1)
    result['rss_after_load_mb'] = rss_mb()
    latencies: list[float] = []
    rtfs: list[float] = []
    wers: list[float] = []
    cers: list[float] = []
    exact = 0
    for sample in samples:
        sr, audio = read_wav(Path(sample['file']))
        if sr != 16000:
            result['samples'].append({**sample, 'error': f'sample_rate={sr}, esperado 16000'})
            continue
        duration_s = len(audio) / 16000.0
        row: dict = {**sample, 'duration_s': round(duration_s, 3)}
        try:
            text, infer_ms = backend.recognize(audio)
        except Exception as exc:  # noqa: BLE001
            row['error'] = f'{type(exc).__name__}: {exc}'
            result['samples'].append(row)
            continue
        row['hypothesis'] = text
        row.update(wer_cer(sample['reference'], text))
        row['inference_ms'] = round(infer_ms, 1)
        row['rtf'] = round((infer_ms / 1000.0) / max(duration_s, 1e-6), 3)
        row['rss_mb'] = rss_mb()
        latencies.append(infer_ms)
        rtfs.append(row['rtf'])
        wers.append(row['wer'])
        cers.append(row['cer'])
        exact += 1 if row['exact_match'] else 0
        # Streaming API (when exposed): first partial + finalize latency.
        if hasattr(backend, 'create_stream') and hasattr(backend, 'feed_chunk'):
            try:
                sess = backend.create_stream()
                t_stream = time.perf_counter()
                first_partial = None
                feed_ms = 0.0
                for i in range(0, len(audio), 3200):  # 200 ms feed chunks
                    t_feed = time.perf_counter()
                    resp = backend.feed_chunk(sess, audio[i:i + 3200])
                    feed_ms += (time.perf_counter() - t_feed) * 1000
                    if first_partial is None and resp.get('partial_text'):
                        first_partial = (time.perf_counter() - t_stream) * 1000
                fin = backend.finish_stream(sess)
                row['streaming_text'] = fin.get('text', '')
                row['streaming_match_offline'] = fin.get('text', '') == text
                row['first_partial_ms'] = round(first_partial, 1) if first_partial is not None else None
                row['finalize_ms'] = round(fin.get('finalize_ms', 0.0), 1)
                row['streaming_inference_ms'] = round(fin.get('inference_ms', 0.0), 1)
            except Exception as exc:  # noqa: BLE001
                row['streaming_error'] = f'{type(exc).__name__}: {exc}'
        result['samples'].append(row)
        for _ in range(max(0, repeats - 1)):
            backend.recognize(audio)  # warm/steady-state timing only
    # Silence hallucination check: 1 s of digital silence must stay empty.
    try:
        silence_text, _ = backend.recognize(np.zeros(16000, dtype=np.float32))
        result['silence_1s_text'] = silence_text
        result['silence_hallucinated'] = bool(silence_text.strip())
    except Exception as exc:  # noqa: BLE001
        result['silence_error'] = f'{type(exc).__name__}: {exc}'
    result['rss_steady_mb'] = rss_mb()
    if latencies:
        result['summary'] = {
            'n': len(latencies),
            'wer_mean': round(statistics.mean(wers), 4),
            'cer_mean': round(statistics.mean(cers), 4),
            'exact_match_rate': round(exact / len(latencies), 4),
            'latency_ms_p50': percentile(latencies, 50),
            'latency_ms_p95': percentile(latencies, 95),
            'latency_ms_p99': percentile(latencies, 99),
            'rtf_mean': round(statistics.mean(rtfs), 3),
            'rtf_max': round(max(rtfs), 3),
        }
    try:
        backend.close()
    except Exception:
        pass
    return result


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--samples', required=True, type=Path, help='TSV: <wav>\\t<referência>')
    p.add_argument('--backends', nargs='+', required=True, help='IDs do catálogo (ex.: nemotron_ptbr_int4 orukeet_int8)')
    p.add_argument('--models-root', type=Path, default=Path('/data/models'))
    p.add_argument('--threads', type=int, nargs='+', default=[2])
    p.add_argument('--chunk-ms', type=int, default=560)
    p.add_argument('--repeats', type=int, default=1)
    p.add_argument('--out', type=Path, required=True, help='JSON de resultados')
    p.add_argument('--csv', type=Path, default=None, help='CSV por amostra (opcional)')
    args = p.parse_args()
    samples = load_samples(args.samples)
    report = {'host': host_info(), 'samples_file': str(args.samples), 'n_samples': len(samples),
              'models_root': str(args.models_root), 'backends': []}
    for model in args.backends:
        for threads in args.threads:
            print(f'[bench] {model} threads={threads} ...', flush=True)
            report['backends'].append(bench_backend(model, args.models_root, samples,
                                                    threads=threads, chunk_ms=args.chunk_ms,
                                                    repeats=args.repeats))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(f'[bench] JSON: {args.out}')
    if args.csv:
        rows = []
        for b in report['backends']:
            for s in b.get('samples', []):
                rows.append({'model': b['model'], 'threads': b['threads'], **{k: s.get(k) for k in (
                    'file', 'duration_s', 'reference', 'hypothesis', 'wer', 'wer_raw', 'cer',
                    'exact_match', 'inference_ms', 'rtf', 'first_partial_ms', 'finalize_ms',
                    'streaming_match_offline', 'error')}})
        if rows:
            with args.csv.open('w', newline='', encoding='utf-8') as fh:
                w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
                w.writeheader()
                w.writerows(rows)
            print(f'[bench] CSV: {args.csv}')
    for b in report['backends']:
        s = b.get('summary')
        print(f"  {b['model']} t={b['threads']}: " + (
            f"skipped: {b['skipped']}" if b.get('skipped') else
            f"n={s['n']} WER={s['wer_mean']} CER={s['cer_mean']} exact={s['exact_match_rate']} "
            f"RTF_mean={s['rtf_mean']} P50={s['latency_ms_p50']}ms P95={s['latency_ms_p95']}ms "
            f"load={b['load_ms']}ms rss={b['rss_steady_mb']}MB"))


if __name__ == '__main__':
    main()
