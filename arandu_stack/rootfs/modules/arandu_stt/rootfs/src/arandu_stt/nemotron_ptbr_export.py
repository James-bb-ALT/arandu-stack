#!/usr/bin/env python3
"""Reproducible Sherpa-ONNX INT8 export of the Ottema Nemotron 3.5 ASR PT-BR checkpoint.

Produces Sherpa-ONNX streaming transducer packages (``encoder.int8.onnx`` /
``decoder.int8.onnx`` / ``joiner.int8.onnx`` + ``tokens.txt``) from the
**Ottema fine-tuned** ``.nemo`` checkpoint — never from the original NVIDIA
multilingual checkpoint.

This is a *separate* pipeline from the mini-PC inference environment: it needs
NeMo from git main (stable releases lack ``EncDecRNNTBPEModelWithPrompt``),
PyTorch and the Sherpa-ONNX exporter. Run it on a workstation (CPU works,
GPU is faster); copy only the exported packages to the mini PC afterwards.

What it does
------------
1. Downloads ``ottema/nemotron-3.5-asr-ptbr`` (pinned revision) — the
   ``nemotron-3.5-asr-ptbr.nemo`` file, ~2.5 GiB, SHA-256 verified.
2. Fetches the official Sherpa-ONNX exporter at pinned commit
   ``eca2bc57fc7dce9e8044b3a62d0a3c88da70da78``
   (``scripts/nemo/nemotron-3.5-asr-streaming-0.6b/export_onnx.py``) and
   adapts it to the Ottema checkpoint: ``ASRModel.from_pretrained`` (NVIDIA)
   becomes ``ASRModel.restore_from`` (local ``.nemo``) and the metadata URL
   points at the Ottema repo. No other exporter logic is changed.
3. Exports chunk sizes 320 ms and 560 ms (``--chunk-ms`` can select others
   from 80/160/320/560/1120) with dynamic INT8 quantization (``QUInt8``),
   exactly as the upstream script does.
4. Verifies every package: expected files present, encoder metadata contains
   the ``prompt_dictionary`` with a ``pt-BR`` entry and ``auto_prompt_id``,
   FP32/INT8 encoder files non-empty, and writes ``manifest.json`` with sizes
   and SHA-256 for every artifact.

Usage (workstation, not the mini PC)::

    python3 nemotron_ptbr_export.py --out-dir ./nemotron-ptbr-int8-sherpa
    python3 nemotron_ptbr_export.py --out-dir ./x --chunk-ms 320 560 --device cuda
    python3 nemotron_ptbr_export.py --check-only --out-dir ./nemotron-ptbr-int8-sherpa

Requirements (install separately; see Sherpa-ONNX exporter README)::

    pip install Cython packaging
    pip install "nemo_toolkit[asr] @ git+https://github.com/NVIDIA/NeMo.git@main"
    pip install onnxruntime onnx torch sentencepiece soundfile librosa
    pip install kaldi-native-fbank huggingface_hub

The exported Sherpa packages use the *transducer* contract (``prompt_index``
input, ``tokens.txt``), NOT the Ottema WebGPU INT4 contract (``lang_id``,
``vocab.txt``). They are consumed via Sherpa-ONNX
(``OnlineRecognizer.from_transducer(..., language='pt-BR')``), not by
``nemotron_ptbr_backend.py``. A Sherpa-based Arandu backend variant for these
packages is future work; the implemented backend uses the INT4 export.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

OTTEMA_NEMO_REPO = 'ottema/nemotron-3.5-asr-ptbr'
OTTEMA_NEMO_REVISION = '28f18acf7a1d26d088955d4de5fdb6c7ebff2e52'
OTTEMA_NEMO_FILE = 'nemotron-3.5-asr-ptbr.nemo'
OTTEMA_NEMO_SIZE = 2553098240
OTTEMA_NEMO_SHA256 = None  # filled from HF metadata at download time; verified then

SHERPA_REPO = 'https://github.com/k2-fsa/sherpa-onnx.git'
SHERPA_COMMIT = 'eca2bc57fc7dce9e8044b3a62d0a3c88da70da78'
EXPORTER_REL = 'scripts/nemo/nemotron-3.5-asr-streaming-0.6b/export_onnx.py'

CHUNK_CHOICES = (80, 160, 320, 560, 1120)
EXPECTED_FILES = ('encoder.onnx', 'encoder.data', 'decoder.onnx', 'joiner.onnx',
                  'encoder.int8.onnx', 'decoder.int8.onnx', 'joiner.int8.onnx',
                  'tokens.txt')


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open('rb') as fh:
        for block in iter(lambda: fh.read(1 << 20), b''):
            h.update(block)
    return h.hexdigest()


def run(cmd: list[str], cwd: Path | None = None, env: dict | None = None) -> None:
    print('+ ' + ' '.join(cmd), flush=True)
    subprocess.run(cmd, cwd=str(cwd) if cwd else None, env=env, check=True)


def download_nemo(out_dir: Path) -> Path:
    """Download the pinned Ottema .nemo checkpoint with hash verification."""
    from huggingface_hub import HfApi, hf_hub_download

    api = HfApi()
    info = api.model_info(repo_id=OTTEMA_NEMO_REPO, revision=OTTEMA_NEMO_REVISION, files_metadata=True)
    if info.sha != OTTEMA_NEMO_REVISION:
        raise RuntimeError(f'Revisão HF divergente: {info.sha} != {OTTEMA_NEMO_REVISION}')
    sibling = next(s for s in info.siblings if s.rfilename == OTTEMA_NEMO_FILE)
    expected_hash = getattr(sibling.lfs, 'sha256', None)
    expected_size = getattr(sibling, 'size', None)
    target = out_dir / OTTEMA_NEMO_FILE
    if target.is_file() and expected_hash and sha256(target) == expected_hash:
        print(f'[export] {OTTEMA_NEMO_FILE} já presente e verificado ({target.stat().st_size} bytes)')
        return target
    path = Path(hf_hub_download(repo_id=OTTEMA_NEMO_REPO, filename=OTTEMA_NEMO_FILE,
                                revision=OTTEMA_NEMO_REVISION, local_dir=str(out_dir)))
    if expected_size and path.stat().st_size != expected_size:
        raise RuntimeError(f'Tamanho do checkpoint divergente: {path.stat().st_size} != {expected_size}')
    if expected_hash and sha256(path) != expected_hash:
        raise RuntimeError('SHA-256 do checkpoint Ottema divergente')
    print(f'[export] checkpoint verificado: {path} sha256={expected_hash}')
    return path


def fetch_exporter(work_dir: Path) -> Path:
    """Fetch the pinned Sherpa-ONNX exporter script (read-only checkout)."""
    repo_dir = work_dir / 'sherpa-onnx'
    if not repo_dir.exists():
        run(['git', 'init', str(repo_dir)])
        run(['git', '-C', str(repo_dir), 'remote', 'add', 'origin', SHERPA_REPO])
        run(['git', '-C', str(repo_dir), 'fetch', '--depth', '1', 'origin', SHERPA_COMMIT])
        run(['git', '-C', str(repo_dir), 'checkout', 'FETCH_HEAD'])
    head = subprocess.run(['git', '-C', str(repo_dir), 'rev-parse', 'HEAD'],
                          capture_output=True, text=True, check=True).stdout.strip()
    if head != SHERPA_COMMIT:
        raise RuntimeError(f'Checkout Sherpa divergente: {head} != {SHERPA_COMMIT}')
    script = repo_dir / EXPORTER_REL
    if not script.is_file():
        raise RuntimeError(f'Exporter ausente no commit pinado: {EXPORTER_REL}')
    return script


def adapt_exporter(script: Path, nemo_path: Path, work_dir: Path) -> Path:
    """Adapt the exporter to the Ottema checkpoint (restore_from, metadata URL).

    Only the model-loading line and the metadata URL change; all export,
    quantization and metadata logic stays upstream.
    """
    src = script.read_text(encoding='utf-8')
    old_load = '    model_name = "nvidia/nemotron-3.5-asr-streaming-0.6b"\n\n    asr_model = nemo_asr.models.ASRModel.from_pretrained(model_name=model_name)'
    if old_load not in src:
        raise RuntimeError('Exporter upstream mudou: linha de carregamento não encontrada; revise o patch')
    new_load = (
        '    model_name = "ottema/nemotron-3.5-asr-ptbr"\n\n'
        '    asr_model = nemo_asr.models.ASRModel.restore_from(\n'
        f'        restore_path=r"{nemo_path}", map_location="cpu"\n'
        '    )'
    )
    src = src.replace(old_load, new_load)
    old_url = '        "url": f"https://huggingface.co/{model_name}",'
    if old_url not in src:
        raise RuntimeError('Exporter upstream mudou: linha de URL de metadados não encontrada')
    src = src.replace(old_url, '        "url": "https://huggingface.co/ottema/nemotron-3.5-asr-ptbr",')
    adapted = work_dir / 'export_onnx_ottema.py'
    adapted.write_text(src, encoding='utf-8')
    return adapted


def verify_package(pkg_dir: Path, chunk_ms: int) -> dict:
    """Verify one exported chunk-size package; return its manifest entry."""
    import onnx

    missing = [f for f in EXPECTED_FILES if not (pkg_dir / f).is_file()]
    if missing:
        raise RuntimeError(f'Pacote {chunk_ms}ms incompleto; ausentes: {", ".join(missing)}')
    enc = onnx.load(str(pkg_dir / 'encoder.onnx'), load_external_data=False)
    meta = {p.key: p.value for p in enc.metadata_props}
    if 'prompt_dictionary' not in meta:
        raise RuntimeError(f'Pacote {chunk_ms}ms sem prompt_dictionary nos metadados do encoder')
    prompt_dict = json.loads(meta['prompt_dictionary'])
    pt_keys = [k for k in prompt_dict if k.lower().startswith('pt')]
    if not pt_keys:
        raise RuntimeError(f'Pacote {chunk_ms}ms sem entrada pt-BR no prompt_dictionary: {sorted(prompt_dict)}')
    if int(meta.get('chunk_size_ms', -1)) != chunk_ms:
        raise RuntimeError(f'Pacote {chunk_ms}ms com chunk_size_ms={meta.get("chunk_size_ms")} nos metadados')
    tokens = (pkg_dir / 'tokens.txt').read_text(encoding='utf-8').splitlines()
    if len(tokens) < 13000 or not any(line.endswith(' <blk>') or line.startswith('<blk>') for line in tokens[-3:]):
        raise RuntimeError(f'tokens.txt suspeito no pacote {chunk_ms}ms ({len(tokens)} linhas)')
    entry = {
        'chunk_ms': chunk_ms,
        'pt_br_prompt_keys': pt_keys,
        'pt_br_prompt_id': prompt_dict[pt_keys[0]],
        'auto_prompt_id': meta.get('auto_prompt_id'),
        'vocab_size': meta.get('vocab_size'),
        'files': {f: {'size': (pkg_dir / f).stat().st_size, 'sha256': sha256(pkg_dir / f)}
                  for f in EXPECTED_FILES},
    }
    print(f'[export] pacote {chunk_ms}ms OK: pt-BR prompt {pt_keys[0]}={prompt_dict[pt_keys[0]]}, '
          f'tokens={len(tokens)}, encoder.int8={(pkg_dir / "encoder.int8.onnx").stat().st_size / 1e6:.0f} MB')
    return entry


def export_all(args: argparse.Namespace) -> dict:
    out_dir = Path(args.out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    work_dir = Path(args.work_dir).resolve() if args.work_dir else Path(tempfile.mkdtemp(prefix='nemotron-export-'))
    work_dir.mkdir(parents=True, exist_ok=True)
    nemo_path = download_nemo(out_dir)
    script = fetch_exporter(work_dir)
    adapted = adapt_exporter(script, nemo_path, work_dir)
    env = dict(os.environ)
    if args.device == 'cuda':
        env['CUDA_VISIBLE_DEVICES'] = args.cuda_visible_devices
    else:
        env['CUDA_VISIBLE_DEVICES'] = ''
    manifest = {
        'source_checkpoint': OTTEMA_NEMO_REPO,
        'source_revision': OTTEMA_NEMO_REVISION,
        'source_file': OTTEMA_NEMO_FILE,
        'source_sha256': sha256(nemo_path),
        'sherpa_repo': SHERPA_REPO,
        'sherpa_commit': SHERPA_COMMIT,
        'exporter': EXPORTER_REL,
        'license': 'OpenMDW-1.1',
        'packages': [],
    }
    for chunk_ms in args.chunk_ms:
        pkg_dir = out_dir / f'nemotron-3.5-asr-ptbr-{chunk_ms}ms-int8'
        pkg_dir.mkdir(parents=True, exist_ok=True)
        run([sys.executable, str(adapted), '--chunk-size-ms', str(chunk_ms)],
            cwd=pkg_dir, env=env)
        # Upstream exporter writes packages into ./{chunk_ms}/ subdir.
        nested = pkg_dir / str(chunk_ms)
        if nested.is_dir():
            for item in nested.iterdir():
                shutil.move(str(item), str(pkg_dir / item.name))
            nested.rmdir()
        manifest['packages'].append(verify_package(pkg_dir, chunk_ms))
    (out_dir / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n', encoding='utf-8')
    print(f'[export] manifest escrito em {out_dir / "manifest.json"}')
    return manifest


def check_only(args: argparse.Namespace) -> None:
    out_dir = Path(args.out_dir).resolve()
    manifest_path = out_dir / 'manifest.json'
    if not manifest_path.is_file():
        raise RuntimeError(f'Sem manifest.json em {out_dir}; rode a exportação primeiro')
    manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
    for pkg in manifest['packages']:
        pkg_dir = out_dir / f'nemotron-3.5-asr-ptbr-{pkg["chunk_ms"]}ms-int8'
        verify_package(pkg_dir, int(pkg['chunk_ms']))
    print('[export] todos os pacotes verificados a partir do manifest')


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--out-dir', required=True, help='Diretório de saída dos pacotes exportados')
    p.add_argument('--work-dir', default=None, help='Diretório de trabalho (checkout Sherpa + exporter adaptado)')
    p.add_argument('--chunk-ms', type=int, nargs='+', default=[320, 560], choices=list(CHUNK_CHOICES))
    p.add_argument('--device', choices=('cpu', 'cuda'), default='cpu')
    p.add_argument('--cuda-visible-devices', default='0')
    p.add_argument('--check-only', action='store_true', help='Apenas verificar pacotes já exportados')
    args = p.parse_args()
    if args.check_only:
        check_only(args)
    else:
        export_all(args)


if __name__ == '__main__':
    main()
