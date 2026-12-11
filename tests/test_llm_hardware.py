"""Testes unitários de arandu_llm.hardware (fixtures, sem tocar na máquina)."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]
                       / "arandu_stack/rootfs/modules/arandu_llm/rootfs/src/src"))

from arandu_llm.hardware import (  # noqa: E402
    GIB, MIB, PRESETS, CpuFeatures, CpuInfo, GpuInfo, HardwareInfo,
    MemoryInfo, detect_hardware, parse_cpuinfo, parse_cpulist,
    parse_meminfo, parse_nvidia_smi_csv, preset_config, recommend_preset,
    safe_cpu_features,
)

SKYLAKE_FLAGS = ("fpu vme de pse tsc msr pae mce cx8 apic sep mtrr pge mca "
                 "cmov pat pse36 clflush dts acpi mmx fxsr sse sse2 ss ht tm "
                 "pbe syscall nx pdpe1gb rdtscp lm constant_tsc art arch_perfmon "
                 "pebs bts rep_good nopl xtopology nonstop_tsc cpuid aperfmperf "
                 "pni pclmulqdq dtes64 monitor ds_cpl vmx est tm2 ssse3 sdbg "
                 "fma cx16 xtpr pdcm pcid sse4_1 sse4_2 x2apic movbe popcnt "
                 "tsc_deadline_timer aes xsave avx f16c rdrand lahf_lm abm "
                 "3dnowprefetch cpuid_fault epb invpcid_single pti ssbd "
                 "ibrs ibpb stibp tpr_shadow vnmi flexpriority ept vpid "
                 "ept_ad fsgsbase tsc_adjust bmi1 hle avx2 smep bmi2 erms "
                 "invpcid rtm mpx rdseed adx smap clflushopt intel_pt xsaveopt "
                 "xsavec xgetbv1 xsaves dtherm ida arat pln pts hwp hwp_notify "
                 "hwp_act_window hwp_epp md_clear flush_l1d")


def cpuinfo(model_name, family, model, cores, threads_per_core=1,
            flags=SKYLAKE_FLAGS, vendor="GenuineIntel", stepping=3):
    blocks = []
    logical = cores * threads_per_core
    for i in range(logical):
        blocks.append("\n".join([
            f"processor\t: {i}",
            f"vendor_id\t: {vendor}",
            f"cpu family\t: {family}",
            f"model\t\t: {model}",
            f"model name\t: {model_name}",
            f"stepping\t: {stepping}",
            f"physical id\t: 0",
            f"core id\t\t: {i % cores}",
            f"cpu cores\t: {cores}",
            f"flags\t\t: {flags}",
        ]))
    return "\n\n".join(blocks) + "\n"


I5_6500T = cpuinfo("Intel(R) Core(TM) i5-6500T CPU @ 2.50GHz", 6, 94, 4)
XEON_2673V4 = cpuinfo("Intel(R) Xeon(R) CPU E5-2673 v4 @ 2.30GHz", 6, 79, 20,
                      threads_per_core=2, stepping=1)
MODERN_FLAGS = SKYLAKE_FLAGS + " avx512f avx512dq avx512bw avx512vl avx512_vnni amx_tile amx_int8 amx_bf16"
SAPPHIRE = cpuinfo("Intel(R) Xeon(R) Platinum 8480+", 6, 143, 56,
                   threads_per_core=2, flags=MODERN_FLAGS, stepping=8)
# Skylake com flags impossíveis (hipervisor/cpuinfo adulterado).
SKYLAKE_LYING = cpuinfo("Intel(R) Core(TM) i5-6500T CPU @ 2.50GHz", 6, 94, 4,
                        flags=MODERN_FLAGS)

MEMINFO_16G = ("MemTotal:       16384000 kB\nMemFree:         1024000 kB\n"
               "MemAvailable:    8192000 kB\nSwapTotal:       2097152 kB\n")

GTX_1650 = "0, NVIDIA GeForce GTX 1650, 4096, 3800, 7.5, 550.54.14, 00000000:01:00.0\n"
P100 = "0, Tesla P100-PCIE-16GB, 16384, 16000, 6.0, 550.54.14, 00000000:02:00.0\n"
DUAL = GTX_1650 + "1, NVIDIA GeForce RTX 4070, 12288, 12000, 8.9, 550.54.14, 00000000:03:00.0\n"


def hw(cpu_text=I5_6500T, mem=MEMINFO_16G, gpus=()):
    return HardwareInfo(cpu=parse_cpuinfo(cpu_text),
                        memory=parse_meminfo(mem), gpus=tuple(gpus))


class TestCpuParsing(unittest.TestCase):
    def test_i5_6500t_skylake_avx2_only(self):
        cpu = parse_cpuinfo(I5_6500T)
        self.assertEqual(cpu.microarch, "skylake")
        self.assertEqual((cpu.physical_cores, cpu.logical_cores), (4, 4))
        self.assertTrue(cpu.features.avx and cpu.features.avx2
                        and cpu.features.fma)
        self.assertFalse(cpu.features.avx512 or cpu.features.vnni
                         or cpu.features.amx)

    def test_xeon_broadwell_physical_vs_logical(self):
        cpu = parse_cpuinfo(XEON_2673V4)
        self.assertEqual(cpu.microarch, "broadwell")
        self.assertEqual((cpu.physical_cores, cpu.logical_cores), (20, 40))

    def test_modern_avx512_vnni_amx(self):
        cpu = parse_cpuinfo(SAPPHIRE)
        self.assertTrue(cpu.features.avx512 and cpu.features.vnni
                        and cpu.features.amx)
        self.assertEqual(safe_cpu_features(cpu).enabled(),
                         ("avx", "avx2", "avx512", "fma", "vnni", "amx"))

    def test_skylake_never_enables_avx512_vnni_amx(self):
        cpu = parse_cpuinfo(SKYLAKE_LYING)
        self.assertTrue(cpu.features.avx512)  # flag lida, mas não ativável
        safe = safe_cpu_features(cpu)
        self.assertFalse(safe.avx512 or safe.vnni or safe.amx)

    def test_skylake_x_retains_detected_avx512(self):
        from arandu_llm.hardware import CpuInfo, CpuFeatures
        cpu = CpuInfo(microarch='skylake_x', family=6, model=85,
                      features=CpuFeatures(avx=True, avx2=True, avx512=True))
        self.assertTrue(safe_cpu_features(cpu).avx512)
        config = preset_config("cpu_modern", hw(SKYLAKE_LYING))
        self.assertNotIn("avx512", config.cpu_features_enabled)
        self.assertNotIn("vnni", config.cpu_features_enabled)
        self.assertTrue(any("Skylake" in n for n in config.notes))

    def test_arm_cpuinfo(self):
        text = ("processor\t: 0\nmodel name\t: ARMv8 Processor rev 4\n"
                "Features\t: fp asimd evtstrm aes pmull sha1 sha2 crc32\n\n"
                "processor\t: 1\nmodel name\t: ARMv8 Processor rev 4\n"
                "Features\t: fp asimd evtstrm aes pmull sha1 sha2 crc32 i8mm\n")
        cpu = parse_cpuinfo(text, "arm64")
        self.assertEqual(cpu.architecture, "aarch64")
        self.assertEqual(cpu.logical_cores, 2)
        # Intersecção: i8mm só num núcleo -> vnni desligado.
        self.assertTrue(cpu.features.avx)
        self.assertFalse(cpu.features.vnni)

    def test_empty_cpuinfo_is_safe(self):
        cpu = parse_cpuinfo("")
        self.assertEqual((cpu.physical_cores, cpu.logical_cores), (1, 1))
        self.assertEqual(cpu.features, CpuFeatures())


class TestMemoryAndNuma(unittest.TestCase):
    def test_meminfo(self):
        mem = parse_meminfo(MEMINFO_16G)
        self.assertEqual(mem.total_bytes, 16384000 * 1024)
        self.assertEqual(mem.available_bytes, 8192000 * 1024)

    def test_cpulist(self):
        self.assertEqual(parse_cpulist("0-3,8,10-11"), (0, 1, 2, 3, 8, 10, 11))
        self.assertEqual(parse_cpulist(""), ())


class TestGpuParsing(unittest.TestCase):
    def test_gtx1650(self):
        (gpu,) = parse_nvidia_smi_csv(GTX_1650)
        self.assertEqual(gpu.vram_total_bytes, 4096 * MIB)
        self.assertEqual(gpu.cuda_capability, (7, 5))
        self.assertFalse(gpu.is_pascal)
        self.assertIn("cuda", gpu.backends)

    def test_p100_is_pascal(self):
        (gpu,) = parse_nvidia_smi_csv(P100)
        self.assertTrue(gpu.is_pascal)
        self.assertEqual(gpu.cuda_capability, (6, 0))

    def test_garbage_lines_ignored(self):
        self.assertEqual(parse_nvidia_smi_csv("no devices\n\n"), ())


class TestRecommendPreset(unittest.TestCase):
    def test_cpu_only_legacy_and_modern(self):
        self.assertEqual(recommend_preset(hw()), "cpu_legacy_avx2")
        self.assertEqual(recommend_preset(hw(XEON_2673V4)), "cpu_modern")

    def test_low_ram_forces_legacy(self):
        small = "MemTotal: 4096000 kB\nMemAvailable: 2048000 kB\n"
        self.assertEqual(recommend_preset(hw(XEON_2673V4, small)),
                         "cpu_legacy_avx2")

    def test_gpu_presets(self):
        self.assertEqual(recommend_preset(
            hw(XEON_2673V4, gpus=parse_nvidia_smi_csv(GTX_1650))),
            "low_vram_gpu")
        self.assertEqual(recommend_preset(
            hw(XEON_2673V4, gpus=parse_nvidia_smi_csv(P100))),
            "nvidia_pascal")
        self.assertEqual(recommend_preset(
            hw(XEON_2673V4, gpus=parse_nvidia_smi_csv(DUAL))), "multi_gpu")
        big = GpuInfo(0, "RTX 4090", "nvidia", vram_total_bytes=24 * GIB,
                      cuda_capability=(8, 9), backends=("cuda",))
        self.assertEqual(recommend_preset(hw(XEON_2673V4, gpus=[big])),
                         "hybrid_cpu_gpu")

    def test_igpu_alone_stays_cpu_preset(self):
        igpu = GpuInfo(0, "Intel GPU (0x1912)", "intel", integrated=True,
                       backends=("vulkan", "sycl", "openvino"))
        self.assertEqual(recommend_preset(hw(gpus=[igpu])), "cpu_legacy_avx2")


class TestPresetConfig(unittest.TestCase):
    def test_all_presets_build(self):
        hardware = hw(XEON_2673V4, gpus=parse_nvidia_smi_csv(DUAL))
        for name in PRESETS:
            config = preset_config(name, hardware)
            self.assertEqual(config.name, name)
            self.assertLessEqual(config.ubatch_size, config.batch_size)
            json.dumps(config.to_dict())

    def test_legacy_threads_from_physical_cores(self):
        config = preset_config("cpu_legacy_avx2", hw())
        self.assertEqual(config.threads, 4)
        self.assertEqual(config.gpu_layers, 0)
        self.assertTrue(config.prompt_cache)

    def test_pascal_disables_flash_and_kv_quant(self):
        hardware = hw(XEON_2673V4, gpus=parse_nvidia_smi_csv(P100))
        config = preset_config("hybrid_cpu_gpu", hardware)  # pede FA+kv q8
        self.assertFalse(config.flash_attention)
        self.assertEqual(config.kv_cache_type_v, "f16")

    def test_multi_gpu_tensor_split(self):
        hardware = hw(XEON_2673V4, gpus=parse_nvidia_smi_csv(DUAL))
        config = preset_config("multi_gpu", hardware)
        self.assertEqual(config.tensor_split, (1.0, 1.0))
        self.assertEqual(config.gpu_layers, -1)
        self.assertEqual(config.split_mode, "layer")

    def test_custom_overrides_and_validation(self):
        config = preset_config("custom", hw(), overrides={"threads": 2,
                                                          "context_size": 2048})
        self.assertEqual((config.threads, config.context_size), (2, 2048))
        self.assertTrue(any("cpu_legacy_avx2" in n for n in config.notes))
        with self.assertRaises(ValueError):
            preset_config("custom", hw(), overrides={"nope": 1})
        with self.assertRaises(ValueError):
            preset_config("does_not_exist", hw())

    def test_threads_clamped_to_logical(self):
        config = preset_config("custom", hw(), overrides={"threads": 999})
        self.assertEqual(config.threads, 4)

    def test_prompt_cache_clamped_by_ram(self):
        small = "MemTotal: 2097152 kB\nMemAvailable: 1048576 kB\n"
        config = preset_config("cpu_modern", hw(XEON_2673V4, small))
        self.assertLessEqual(config.prompt_cache_bytes, 1048576 * 1024 // 8)


def write(path: Path, text: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


class TestDetectHardwareInjected(unittest.TestCase):
    def make_sysfs(self, root: Path):
        # Intel iGPU sem VRAM dedicada (device fictício; nada presumido).
        write(root / "class/drm/card0/device/vendor", "0x8086\n")
        write(root / "class/drm/card0/device/device", "0x1912\n")
        # Conector do mesmo card não deve duplicar a GPU.
        write(root / "class/drm/card0-HDMI-A-1/device/vendor", "0x8086\n")
        write(root / "devices/system/node/node0/cpulist", "0-19\n")
        write(root / "devices/system/node/node0/distance", "10 20\n")
        write(root / "devices/system/node/node1/cpulist", "20-39\n")
        write(root / "devices/system/node/node1/distance", "20 10\n")

    def test_end_to_end_with_runner_and_sysfs(self):
        with tempfile.TemporaryDirectory() as tmp:
            sysfs = Path(tmp) / "sys"
            self.make_sysfs(sysfs)
            seen = []

            def runner(command):
                seen.append(command)
                return GTX_1650

            info = detect_hardware(cpuinfo_text=XEON_2673V4,
                                   meminfo_text=MEMINFO_16G,
                                   sysfs_root=sysfs, runner=runner,
                                   architecture="x86_64", system="Linux")
            self.assertEqual(seen[0][0], "nvidia-smi")
            self.assertEqual([g.vendor for g in info.gpus], ["nvidia", "intel"])
            igpu = info.gpus[1]
            self.assertTrue(igpu.integrated)
            self.assertIsNone(igpu.vram_total_bytes)
            self.assertNotIn("HD", igpu.name)  # modelo não presumido
            self.assertEqual(info.numa.node_count, 2)
            self.assertEqual(info.numa.nodes[1].cpus, tuple(range(20, 40)))
            self.assertEqual(recommend_preset(info), "low_vram_gpu")
            json.dumps(info.to_dict())

    def test_intel_arc_discrete_vram(self):
        with tempfile.TemporaryDirectory() as tmp:
            sysfs = Path(tmp) / "sys"
            write(sysfs / "class/drm/card0/device/vendor", "0x8086\n")
            write(sysfs / "class/drm/card0/device/device", "0x56a0\n")
            write(sysfs / "class/drm/card0/device/mem_info_vram_total",
                  str(16 * GIB))
            write(sysfs / "class/drm/card0/device/mem_info_vram_used",
                  str(1 * GIB))
            info = detect_hardware(cpuinfo_text=XEON_2673V4,
                                   meminfo_text=MEMINFO_16G, sysfs_root=sysfs,
                                   runner=lambda cmd: None)
            (gpu,) = info.gpus
            self.assertFalse(gpu.integrated)
            self.assertEqual(gpu.vram_free_bytes, 15 * GIB)
            self.assertEqual(recommend_preset(info), "hybrid_cpu_gpu")

    def test_failures_become_warnings_not_exceptions(self):
        with tempfile.TemporaryDirectory() as tmp:
            def boom(command):
                raise RuntimeError("runner partido")

            info = detect_hardware(cpuinfo_text="", meminfo_text="",
                                   proc_root=Path(tmp) / "nope",
                                   sysfs_root=Path(tmp) / "nope",
                                   runner=boom)
            self.assertEqual(info.gpus, ())
            self.assertEqual(info.numa.node_count, 1)
            self.assertTrue(info.warnings)
            self.assertIn(recommend_preset(info), PRESETS)


if __name__ == "__main__":
    unittest.main()
