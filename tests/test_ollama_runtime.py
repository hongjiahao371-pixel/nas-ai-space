"""Do not confuse CPU capabilities or a fallback with AMX inference evidence."""
import importlib.util
from pathlib import Path
import unittest


spec = importlib.util.spec_from_file_location(
    'ollama_acceptance', Path(__file__).resolve().parents[1] / 'scripts/test-ollama-runtime.py')
runtime = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runtime)


class OllamaRuntimeGates(unittest.TestCase):
    def test_amx_requires_tile_and_integer_instructions(self):
        self.assertFalse(runtime.cpu_details('flags : avx2 amx_tile')['amx_capable'])
        self.assertFalse(runtime.cpu_details('Features : asimd fp')['amx_capable'])
        self.assertTrue(runtime.cpu_details('model name : fixture CPU\nflags : amx_tile amx_int8')['amx_capable'])

    def test_amx_gate_rejects_capability_only_zero_buffer_and_fallback(self):
        for log in ('system_info: CPU : AMX_INT8 = 1 |',
                    'load_tensors: AMX model buffer size = 0.00 MiB',
                    'load_tensors: CPU model buffer size = 657.00 MiB\nsystem_info: AMX_INT8 = 1'):
            with self.subTest(log=log), self.assertRaises(ValueError):
                runtime.backend_details(log, require_amx=True)
        actual = runtime.backend_details('load_tensors: AMX model buffer size = 498.75 MiB', require_amx=True)
        self.assertTrue(actual['amx_used'])

    def test_non_amx_remains_explicit_even_after_successful_cpu_inference(self):
        actual = runtime.backend_details('load_tensors: CPU_Mapped model buffer size = 657.00 MiB')
        self.assertFalse(actual['amx_used'])
        self.assertEqual(actual['buffers'], [{'backend': 'CPU_Mapped', 'mib': 657.0}])

    def test_amx_memory_accounting_must_match_actual_cpu_buffers(self):
        backend = runtime.backend_details('load_tensors: AMX model buffer size = 498.75 MiB\n'
                                          'load_tensors: CPU model buffer size = 157.62 MiB')
        loaded = [{'name': 'fixture', 'size_vram': int(498.75 * 1024**2)}]
        runtime.require_cpu_residency(loaded, 'fixture', backend)
        runtime.require_cpu_residency([{'name': 'fixture', 'size_vram': 0}], 'fixture', backend)
        for vram in (123, int(700 * 1024**2), None, -1):
            with self.subTest(vram=vram), self.assertRaises(ValueError):
                runtime.require_cpu_residency([{'name': 'fixture', 'size_vram': vram}], 'fixture', backend)

    def test_gpu_buffers_are_rejected_even_if_api_claims_no_vram(self):
        for name in ('CUDA0', 'Vulkan0', 'ROCm0', 'MTL0', 'Unknown'):
            backend = runtime.backend_details('load_tensors: CPU model buffer size = 157.62 MiB\n'
                                              f'llama_context: {name} compute buffer size = 10.00 MiB')
            with self.subTest(backend=name), self.assertRaises(ValueError):
                runtime.require_cpu_residency([{'name': 'fixture', 'size_vram': 0}], 'fixture', backend)


if __name__ == '__main__':
    unittest.main()
