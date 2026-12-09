/* CPUID probe replicating the MLAS dispatch decisions in ONNX Runtime
 * v1.23.2 (onnxruntime/core/mlas/lib/platform.cpp, MLAS_PLATFORM ctor):
 *  - baseline SSE2 -> AVX (xcr0 & 0x6) -> AVX2/FMA3 (cpuid1 ECX bit12 +
 *    cpuid7.0 EBX bit5) -> QNBit dispatch Avx2
 *  - AVX-VNNI (cpuid7.1 EAX bit4) -> QNBit dispatch Avx2vnni
 *  - AVX512F (cpuid7.0 EBX bit16 + (xcr0 & 0xE0)==0xE0) -> SGEMM Avx512F
 *  - AVX512BW/DQ/VL (cpuid7.0 EBX bits 30,17,31) -> QNBit dispatch Avx512
 *  - AVX512-VNNI (cpuid7.0 ECX bit11) -> QNBit dispatch Avx512vnni
 * Also executes one AVX-512 (zmm) and one VNNI (vpdpbusd) instruction to
 * prove the OS actually saves AVX-512 state (otherwise SIGILL).
 * Prints a JSON-ish summary. No ORT dependency: independent of the wheel.
 */
#include <cpuid.h>
#include <immintrin.h>
#include <stdint.h>
#include <stdio.h>

static uint64_t read_xcr0(void) {
    uint32_t eax, edx;
    __asm__ volatile("xgetbv" : "=a"(eax), "=d"(edx) : "c"(0));
    return ((uint64_t)edx << 32) | eax;
}

int main(void) {
    unsigned int eax, ebx, ecx, edx;
    __cpuid(1, eax, ebx, ecx, edx);
    unsigned int c1_ecx = ecx;
    unsigned int f7_eax, f7_ebx, f7_ecx, f7_edx;
    __cpuid_count(7, 0, f7_eax, f7_ebx, f7_ecx, f7_edx);
    unsigned int f71_eax, f71_ebx, f71_ecx, f71_edx;
    __cpuid_count(7, 1, f71_eax, f71_ebx, f71_ecx, f71_edx);
    uint64_t xcr0 = read_xcr0();

    int avx = (c1_ecx & 0x18000000) == 0x18000000 && (xcr0 & 0x6) == 0x6;
    int avx2 = avx && (c1_ecx & 0x1000) && (f7_ebx & 0x20);
    int avx_vnni = avx2 && (f71_eax & 0x10);
    int avx512f = avx2 && (f7_ebx & 0x10000) && ((xcr0 & 0xE0) == 0xE0);
    int avx512_core = avx512f && ((f7_ebx & 0xC0020000) == 0xC0020000);
    int avx512_vnni = avx512_core && (f7_ecx & 0x800);

    /* Prove AVX-512 actually executes here (OS state support). */
    __m512i z = _mm512_set1_epi32(1);
    __m512i z2 = _mm512_add_epi32(z, z);
    int zsum = _mm512_reduce_add_epi32(z2); /* == 32 */
    __m512i acc = _mm512_setzero_si512();
    __m512i a = _mm512_set1_epi8(1);
    __m512i b = _mm512_set1_epi8(2);
    acc = _mm512_dpbusd_epi32(acc, a, b); /* VNNI vpdpbusd */
    int vnnni_sum = _mm512_reduce_add_epi32(acc); /* 16 lanes * (4 bytes * 1 * 2) = 128 */

    const char *qnbit = "sse2";
    const char *sgemm = "sse";
    if (avx512_vnni) { qnbit = "avx512vnni"; sgemm = "avx512f"; }
    else if (avx512_core) { qnbit = "avx512"; sgemm = "avx512f"; }
    else if (avx_vnni) { qnbit = "avx2vnni"; sgemm = "fma3"; }
    else if (avx2) { qnbit = "avx2"; sgemm = "fma3"; }
    else if (avx) { qnbit = "avx"; sgemm = "avx"; }

    printf("{\n");
    printf("  \"avx\": %s, \"avx2\": %s, \"avx_vnni\": %s,\n",
           avx ? "true" : "false", avx2 ? "true" : "false",
           avx_vnni ? "true" : "false");
    printf("  \"avx512f\": %s, \"avx512_core_bw_dq_vl\": %s, \"avx512_vnni\": %s,\n",
           avx512f ? "true" : "false", avx512_core ? "true" : "false",
           avx512_vnni ? "true" : "false");
    printf("  \"xcr0\": \"0x%llx\", \"xcr0_avx512_ok\": %s,\n",
           (unsigned long long)xcr0, ((xcr0 & 0xE0) == 0xE0) ? "true" : "false");
    printf("  \"mlas_sgemm_kernel\": \"%s\", \"mlas_qnbit_gemm_dispatch\": \"%s\",\n",
           sgemm, qnbit);
    printf("  \"zmm_exec_ok\": %s, \"vpdpbusd_exec_ok\": %s\n",
           zsum == 32 ? "true" : "false",
           vnnni_sum == 128 ? "true" : "false");
    printf("}\n");
    return 0;
}
