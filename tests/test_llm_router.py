from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from pathlib import Path

from microtask_monitor.llm_router import LLMRouter, AllProvidersUnavailable


def config(path: Path, count: int = 2) -> None:
    providers = [{"id": f"p{i}", "name": f"Provider {i}", "model": f"m{i}",
                  "base_url": "https://example.invalid/v1", "priority": i, "enabled": True,
                  "api_key_env": f"KEY{i}", "secret_name": "api_key", "local": False, "timeout": 2}
                 for i in range(count)]
    path.write_text(json.dumps({"providers": providers}), encoding="utf-8")


class RouterTests(unittest.TestCase):
    def test_first_fails_second_succeeds(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = Path(d) / "providers.json"; config(cfg)
            calls = []
            def transport(p, payload, headers, timeout):
                calls.append(p.id)
                if p.id == "p0": raise TimeoutError("simulated")
                return {"choices": [{"message": {"role": "assistant", "content": "ok"}}]}
            import os
            os.environ["KEY0"] = os.environ["KEY1"] = "test"
            router = LLMRouter(config_path=cfg, transport=transport, jitter_seconds=(0, 0))
            result = asyncio.run(router.chat_completion([{"role": "user", "content": "hi"}]))
            self.assertEqual(result["choices"][0]["message"]["content"], "ok")
            self.assertEqual(calls, ["p0", "p1"])
            self.assertEqual(router.health["p0"].failure_count, 1)
            self.assertEqual(router.health["p1"].success_count, 1)

    def test_circuit_opens_after_threshold(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = Path(d) / "providers.json"; config(cfg, 1)
            import os; os.environ["KEY0"] = "test"
            router = LLMRouter(config_path=cfg, transport=lambda *a: (_ for _ in ()).throw(ConnectionError("down")),
                               failure_threshold=3, jitter_seconds=(0, 0))
            for _ in range(3):
                with self.assertRaises(AllProvidersUnavailable):
                    asyncio.run(router.chat_completion([{"role": "user", "content": "hi"}]))
            self.assertTrue(router.health_status()["providers"][0]["circuit_open"])

    def test_all_models_fail(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = Path(d) / "providers.json"; config(cfg)
            import os; os.environ["KEY0"] = os.environ["KEY1"] = "test"
            router = LLMRouter(config_path=cfg, transport=lambda *a: {"choices": []}, jitter_seconds=(0, 0))
            with self.assertRaises(AllProvidersUnavailable):
                asyncio.run(router.chat_completion([{"role": "user", "content": "hi"}]))

    def test_health_persists(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = Path(d) / "providers.json"; config(cfg, 1)
            db = Path(d) / "health.sqlite"
            import os; os.environ["KEY0"] = "test"
            router = LLMRouter(db_path=db, config_path=cfg,
                transport=lambda *a: {"choices": [{"message": {"content": "ok"}}]})
            asyncio.run(router.chat_completion([{"role": "user", "content": "hi"}]))
            restored = LLMRouter(db_path=db, config_path=cfg)
            self.assertEqual(restored.health["p0"].success_count, 1)


if __name__ == "__main__":
    unittest.main()
