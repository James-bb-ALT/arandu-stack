"""Best-effort sampled limits for a resident inference process and its children."""
from __future__ import annotations

import asyncio
import logging
import math
import shutil

from .engine import EngineError

_LOGGER = logging.getLogger('arandu.llm')
_MIB = 1024 * 1024


def process_tree_rss(pid: int) -> tuple[float, set[int]]:
    """Return summed RSS in MiB and process IDs; failures are not zero usage."""
    import psutil
    parent = psutil.Process(pid)
    processes = [parent, *parent.children(recursive=True)]
    total = 0
    pids = set()
    for process in processes:
        try:
            total += process.memory_info().rss
            pids.add(process.pid)
        except psutil.NoSuchProcess:
            if process.pid == pid:
                raise
    return total / _MIB, pids


def process_tree_cpu_seconds(pid: int) -> float:
    import psutil
    parent = psutil.Process(pid)
    total = 0.0
    for process in [parent, *parent.children(recursive=True)]:
        try:
            times = process.cpu_times()
            total += times.user + times.system
        except psutil.NoSuchProcess:
            if process.pid == pid:
                raise
    return total


async def nvidia_process_vram(pids: set[int]) -> float:
    executable = shutil.which('nvidia-smi')
    if not executable:
        raise EngineError('vram_monitor_unavailable', 'nvidia-smi indisponível para medir VRAM por processo')
    process = await asyncio.create_subprocess_exec(
        executable, '--query-compute-apps=pid,used_gpu_memory',
        '--format=csv,noheader,nounits', stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE)
    try:
        stdout, _ = await asyncio.wait_for(process.communicate(), timeout=3)
    except BaseException as exc:
        if process.returncode is None:
            process.kill()
            await process.wait()
        if isinstance(exc, TimeoutError):
            raise EngineError('vram_monitor_unavailable', 'Monitor de VRAM excedeu o tempo limite') from exc
        raise
    if process.returncode:
        raise EngineError('vram_monitor_unavailable', 'Não foi possível medir VRAM por processo')
    total = 0.0
    try:
        lines = stdout.decode('utf-8', 'strict').splitlines()
    except UnicodeError as exc:
        raise EngineError('vram_monitor_unavailable', 'Resposta inválida do monitor de VRAM') from exc
    for line in lines:
        if not line.strip():
            continue
        fields = [field.strip() for field in line.split(',')]
        if len(fields) != 2 or not fields[0].isdigit():
            raise EngineError('vram_monitor_unavailable', 'Resposta inválida do monitor de VRAM')
        if int(fields[0]) in pids:
            try:
                amount = float(fields[1])
                if not math.isfinite(amount) or amount < 0:
                    raise ValueError('invalid VRAM amount')
                total += amount
            except ValueError as exc:
                raise EngineError('vram_monitor_unavailable', 'VRAM do processo não é mensurável') from exc
    return total


class ResourceGuard:
    """Poll usage and stop the subprocess if a limit is exceeded or unmeasurable.

    The polling interval means limits are not a kernel-enforced hard ceiling.
    """

    def __init__(self, process, config, *, interval=0.5):
        self.process = process
        self.config = config
        self.interval = interval
        self.error: EngineError | None = None
        self.task: asyncio.Task | None = None

    async def check(self, *, require_gpu_process=False):
        if not (self.config.ram_limit_mb or self.config.vram_limit_mb):
            return
        try:
            rss, pids = await asyncio.to_thread(process_tree_rss, self.process.pid)
        except Exception as exc:
            raise EngineError('ram_monitor_unavailable', 'Não foi possível medir RAM do processo') from exc
        if self.config.ram_limit_mb and rss > self.config.ram_limit_mb:
            raise EngineError('ram_limit', 'Processo LLM excedeu o limite monitorado de RAM')
        if self.config.vram_limit_mb and self.config.device != 'cpu':
            vram = await nvidia_process_vram(pids)
            if require_gpu_process and vram <= 0:
                raise EngineError('vram_monitor_unavailable',
                                  'Nenhum processo CUDA do LLM foi identificado; VRAM não pode ser verificada')
            if vram > self.config.vram_limit_mb:
                raise EngineError('vram_limit', 'Processo LLM excedeu o limite monitorado de VRAM')

    async def start(self):
        if not (self.config.ram_limit_mb or self.config.vram_limit_mb):
            return
        await self.check()
        self.task = asyncio.create_task(self._watch())

    async def _watch(self):
        while self.process.returncode is None:
            await asyncio.sleep(self.interval)
            if self.process.returncode is not None:
                return
            try:
                await self.check()
            except Exception as exc:
                self.error = exc if isinstance(exc, EngineError) else EngineError(
                    'resource_monitor_unavailable', 'Falha ao monitorar recursos do LLM')
                _LOGGER.warning('LLM interrompido por limite/monitor de recursos: %s', self.error.code)
                if self.process.returncode is None:
                    try:
                        self.process.kill()
                    except ProcessLookupError:
                        pass
                    await self.process.wait()
                return

    async def close(self):
        if self.task is not None:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
            self.task = None
