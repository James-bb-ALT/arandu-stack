from __future__ import annotations

import hashlib
import io
import json
from pathlib import Path
import sys
from unittest.mock import patch

import pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'arandu_stack/rootfs/modules/arandu_llm/rootfs/src/src'))
from arandu_llm import models
from arandu_stack.app import llm_catalog


def test_openvino_registry_manifest_matches_service():
    app = llm_catalog.MODELS['qwen3-0.6b-ir']
    service = models.MODELS['qwen3-0.6b-ir']
    assert app['files'] == service['files']
    assert app['size'] == service['size'] == sum(f['size'] for f in service['files'])
    assert app['revision'] == service['revision']


def test_ir_install_checks_every_file_before_replacing_existing(tmp_path, monkeypatch):
    blobs = {'model.xml': b'<model/>', 'model.bin': b'weights'}
    info = {'format':'openvino-ir', 'repo':'test/repo', 'revision':'123',
            'license':'Apache-2.0', 'file':'model.bin', 'size':sum(map(len, blobs.values())),
            'files':[{'path':name,'size':len(data),'sha256':hashlib.sha256(data).hexdigest()}
                     for name,data in blobs.items()]}
    monkeypatch.setitem(models.MODELS, 'test-ir', info)
    old = tmp_path / 'test-ir'
    old.mkdir()
    (old / 'keep').write_text('previous data')
    def response(url, timeout):
        return io.BytesIO(blobs[url.rsplit('/', 1)[-1]])
    with patch('urllib.request.urlopen', side_effect=response):
        result = models.install(tmp_path, 'test-ir')
    assert result['verified'] and models.model_path(tmp_path, 'test-ir') == old
    assert (Path(result['previous_directory']) / 'keep').read_text() == 'previous data'
    (old / 'model.bin').write_bytes(b'bad data')
    assert not models.installed(tmp_path, 'test-ir')
    blobs['model.bin'] = b'corrupt'
    with patch('urllib.request.urlopen', side_effect=response), pytest.raises(ValueError):
        models.install(tmp_path, 'test-ir')
    assert (old / 'model.bin').read_bytes() == b'bad data'
