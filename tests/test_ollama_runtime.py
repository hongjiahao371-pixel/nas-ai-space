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


if __name__ == '__main__':
    unittest.main()
