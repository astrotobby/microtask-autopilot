from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from pathlib import Path

from microtask_monitor.llm_router import LLMRouter, AllProvidersUnavailable
from microtask_monitor.workers import MultiModelRouterRunner
from microtask_monitor.llm_connect import store_provider_key


def config(path: Path, count: int = 2) -> None:
    providers = [{"id": f"p{i}", "name": f"Provider {i}", "model": f"m{i}",
                  "base_url": "https://example.invalid/v1", "priority": i, "enabled": True,
                  "api_key_env": f"KEY{i}", "secret_name": "api_key", "local": False, "timeout": 2}
                 for i in range(count)]
    path.write_text(json.dumps({"providers": providers}), encoding="utf-8")


class RouterTests(unittest.TestCase):
    def test_hosted_provider_key_uses_existing_secret_vault(self):
        class FakeStore:
            def __init__(self):
                self.saved = None
            def set(self, platform_id, name, value):
                self.saved = (platform_id, name, value)
        store = FakeStore()
        target = store_provider_key("deepseek_v41_uncensored_chainless", "test-secret-value", store=store)
        self.assertEqual(store.saved, ("llm_chainless_uncensored", "api_key", "test-secret-value"))
        self.assertEqual(target, "MicrotaskAutopilot/llm_chainless_uncensored/api_key")

    def test_local_or_unknown_provider_key_is_refused(self):
        with self.assertRaises(ValueError):
            store_provider_key("qwen3_local_llamacpp", "unused", store=object())
        with self.assertRaises(ValueError):
            store_provider_key("not_a_provider", "unused", store=object())

    def test_default_provider_order_matches_requested_priority(self):
        router = LLMRouter()
        self.assertEqual([p.priority for p in router.providers], sorted(p.priority for p in router.providers))
        enabled = [p.id for p in router.providers if p.enabled]
        self.assertEqual(enabled, ["gemini_flash_lite_local", "openrouter_free_gateway"])
        self.assertIn("openrouter_free_gateway", [p.id for p in router.providers])
        self.assertIn("venice_uncensored_openrouter", [p.id for p in router.providers])
        self.assertIn("cydonia_24b_uncensored_openrouter", [p.id for p in router.providers])
        shared = [p for p in router.providers if p.id.endswith("_chainless")]
        self.assertEqual(len(shared), 4)
        self.assertEqual({p.secret_platform for p in shared}, {"llm_chainless_uncensored"})

    def test_provider_without_native_tools_uses_validated_json_tool_emulation(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = Path(d) / "providers.json"
            cfg.write_text(json.dumps({"providers": [{
                "id": "text_only", "name": "Text-only model", "model": "m0",
                "base_url": "https://example.invalid/v1", "priority": 1, "enabled": True,
                "api_key_env": "TEXT_ONLY_KEY", "secret_name": "api_key",
                "supports_tools": False, "local": False, "timeout": 2}]}), encoding="utf-8")
            import os
            os.environ["TEXT_ONLY_KEY"] = "test"
            seen = []
            def transport(provider, payload, headers, timeout):
                seen.append(payload)
                self.assertNotIn("tools", payload)
                self.assertIn('"tool"', payload["messages"][0]["content"])
                return {"choices": [{"message": {"role": "assistant", "content": json.dumps({
                    "tool": "write_output", "arguments": {"path": "demo.txt", "content": "emulated"}})}}]}
            router = LLMRouter(config_path=cfg, transport=transport)
            tools = [{"type": "function", "function": {"name": "write_output", "description": "Write a file",
                      "parameters": {"type": "object", "properties": {"path": {"type": "string"},
                      "content": {"type": "string"}}}}}]
            result = asyncio.run(router.chat_completion([{"role": "user", "content": "write it"}], tools=tools))
            call = result["choices"][0]["message"]["tool_calls"][0]
            self.assertEqual(call["function"]["name"], "write_output")
            self.assertEqual(json.loads(call["function"]["arguments"])["content"], "emulated")
            self.assertEqual(router.active_provider, "text_only")
            self.assertEqual(len(seen), 1)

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

    def test_malformed_tool_call_falls_back(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = Path(d) / "providers.json"; config(cfg)
            import os; os.environ["KEY0"] = os.environ["KEY1"] = "test"
            calls = []
            def transport(p, payload, headers, timeout):
                calls.append(p.id)
                if p.id == "p0":
                    return {"choices": [{"message": {"tool_calls": [
                        {"id": "bad", "function": {"name": "write_output", "arguments": "{not-json"}}]}}]}
                return {"choices": [{"message": {"content": "fallback"}}]}
            router = LLMRouter(config_path=cfg, transport=transport, jitter_seconds=(0, 0))
            result = asyncio.run(router.chat_completion([{"role": "user", "content": "write"}], tools=[]))
            self.assertEqual(calls, ["p0", "p1"])
            self.assertEqual(result["choices"][0]["message"]["content"], "fallback")

    def test_streaming_returns_openai_compatible_chunks(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = Path(d) / "providers.json"; config(cfg, 1)
            import os; os.environ["KEY0"] = "test"
            router = LLMRouter(config_path=cfg, transport=lambda *a: {
                "choices": [{"message": {"role": "assistant", "content": "streamed"}, "finish_reason": "stop"}]})
            chunks = asyncio.run(router.chat_completion(
                [{"role": "user", "content": "hi"}], stream=True))
            async def collect():
                return [chunk async for chunk in chunks]
            values = asyncio.run(collect())
            self.assertEqual(values[0]["object"], "chat.completion.chunk")
            self.assertEqual(values[0]["choices"][0]["delta"]["content"], "streamed")

    def test_agent_tool_loop_retains_tool_result_for_next_model(self):
        class FakeRouter:
            def __init__(self):
                self.calls = []
            async def chat_completion(self, messages, tools=None, **kwargs):
                self.calls.append(messages)
                if len(self.calls) == 1:
                    return {"choices": [{"message": {"role": "assistant", "content": None, "tool_calls": [
                        {"id": "call-1", "type": "function", "function": {
                            "name": "write_output", "arguments": json.dumps({"path": "answer.txt", "content": "verified output"})}}
                    ]}, "finish_reason": "tool_calls"}]}
                return {"choices": [{"message": {"role": "assistant", "content": "Deliverable written."},
                                     "finish_reason": "stop"}]}
        with tempfile.TemporaryDirectory() as d:
            router = FakeRouter()
            runner = MultiModelRouterRunner(router)
            result = runner.run("Create answer.txt", Path(d), 30, lambda: None, lambda _: None)
            output = Path(d) / "output" / "answer.txt"
            self.assertEqual(result.returncode, 0)
            self.assertEqual(output.read_text(encoding="utf-8"), "verified output")
            self.assertEqual(len(router.calls), 2)
            self.assertEqual(router.calls[1][-1]["role"], "tool")
            self.assertIn("answer.txt", router.calls[1][-1]["content"])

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
            self.assertEqual(restored.health_status()["active_provider"], "p0")
            self.assertEqual(restored.health_status()["providers"][0]["success_rate"], 100.0)


if __name__ == "__main__":
    unittest.main()
