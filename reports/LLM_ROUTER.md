# Multi-provider LLM router

## Overview
`microtask_monitor.llm_router.LLMRouter` provides an OpenAI-compatible chat-completions boundary. It orders providers by configured priority, validates responses, records latency and failures, and falls through on timeouts, transport errors, invalid JSON, empty choices and malformed tool calls.

## Configuration

The owner dashboard exposes the router activation switch, provider enablement, priority and OpenAI-compatible base URL under **Automation Settings → Multi-model LLM Router**. The router is off until the owner enables it there (or sets `AUTOPILOT_LLM_ROUTER_ENABLED=1`). The switch is stored in SQLite and the agent worker checks it when selecting its runner.
Edit `microtask_monitor/llm_providers.json`. Hosted endpoint URLs are deliberately blank until the owner configures the vendor's documented OpenAI-compatible base URL and confirms the exact model identifier. Credentials are read from the provider-specific environment variable first, then the existing secret store under platform `llm_<provider_id>`, name `api_key`. Secrets are never stored in SQLite or the JSON file.

Store a hosted key without putting it in source, JSON or SQLite with `py -3 -m microtask_monitor.llm_connect deepseek_v41_flash_uncensored` (replace the provider ID). The command uses a hidden prompt and Windows Credential Manager. Environment variables named in the JSON remain supported as an alternative.

The local Ollama endpoint is `http://127.0.0.1:11434/v1`. The configured local model tags are examples and must exist locally (`ollama list`) before they can answer requests. A final local llama.cpp fallback is also configured for `http://127.0.0.1:9931/v1` using model `qwen3-0.6b` and the existing `QWEN_LOCAL_API_KEY` environment variable. This small model is a last-resort availability fallback, not a quality substitute for a larger local model.

## Reliability
- Default circuit breaker opens after five consecutive failures and cools down after 60 seconds.
- Every request has an overall deadline and each provider has an individual timeout.
- A small random delay separates fallback attempts.
- `force_model="<provider id or model id>"` targets one provider for diagnostics.
- `health_status()` exposes active model, success/failure counts, average latency, last error and breaker state.
- Health is persisted in `llm_provider_health` in the supplied SQLite database.

## Streaming and tool calls
The router returns standard OpenAI chat-completion objects. With `stream=True`, it returns an async iterator of OpenAI-style chunks after the upstream response is fully received and validated. Buffering allows failover if the upstream stream fails before completion; it trades true token-by-token streaming latency for fallback reliability. Tool calls are passed through unchanged after structural validation. The caller must retain the original conversation/tool result history when switching providers, and must make tool execution idempotent: a model retry must never blindly replay a side effect.

## Integration boundary
The existing execution engine currently launches configured external coding-agent runners (rather than issuing raw OpenAI HTTP calls). Those runners manage their own model selection. Route direct chat-completions consumers through this module; to route CLI agents, configure their documented OpenAI-compatible endpoint/base URL to the router service or adapt their runner. Do not replace permission, QA, approval or submission gates with model output.

## Agent integration

When enabled, `available_runner()` adds `MultiModelRouterRunner` ahead of the existing OpenCode/local/paid fallback workers. It reuses the existing workspace-confined file tools and conversation history; the router can select a different provider on each model turn without losing earlier tool results. The optional assistant polish provider can also be selected with `AUTOPILOT_AI_PROVIDER=router`. The router does not grant new task permissions or bypass the execution approval, workspace, QA or submission gates.

## Tests
Run `python -m unittest tests.test_llm_router`. The tests cover ordered fallback, circuit opening, all-provider failure and SQLite health persistence.

### Verified hosted fallback configured on the owner PC

The current owner-PC setup has a working OpenRouter-compatible gateway in the existing LLM7_BASE_URL / LLM7_API_KEY environment. The router now includes openrouter_free_gateway using https://openrouter.ai/api/v1 and recursive/flint-v1.1:free. This exact model returned a successful live chat completion through LLMRouter; the existing legacy model poolside/laguna-m.1:free is retired and is not used. The four requested vendor-specific uncensored model IDs remain placeholders because no matching official endpoint/key pair was found on the machine. The Ollama and llama.cpp local provider entries are disabled until their services respond and the configured model tags are confirmed. Router activation is persisted in the local SQLite setting llm_router_enabled.


## Owner PC provider configuration (December 20, 2026)

The active provider order is OpenAI GPT-6.2 Sol (official API when OPENAI_API_KEY exists), GPT-6.2 Sol through the existing OpenRouter account, then the uncensored model routes on Chainless: deepseek-v4.1-uncensored, glm-5.3-fast-uncensored, glm-5.3-uncensored, and kimi-k3.1-pro-uncensored. The Chainless OpenAI-compatible endpoint is https://chainless.one/v1; see its API reference at https://chainless.one/docs/api and model catalogue at https://chainless.one/models. Chainless requires an active plan and its own cl- API key. One key is shared securely by the three model families under MicrotaskAutopilot/llm_chainless_uncensored/api_key.

Store the Chainless key once using py -3 -m microtask_monitor.llm_connect deepseek_v41_uncensored_chainless. The connector uses a hidden prompt and Windows Credential Manager; the key is then shared with the GLM and Kimi routes. Do not put it in source control, dashboard fields, or a text file.

The official vendor routes are also configured as independent standard-model fallbacks: DeepSeek https://api.deepseek.com / deepseek-flash with DEEPSEEK_API_KEY; Z.ai https://api.z.ai/api/paas/v4 / glm-5.4 with ZAI_API_KEY; Moonshot https://api.moonshot.ai/v1 / kimi-k3.1-pro with MOONSHOT_API_KEY. These official vendor model endpoints are not labelled uncensored. The direct OpenAI route uses https://api.openai.com/v1 / gpt-6.2-sol with OPENAI_API_KEY; the verified GPT route currently uses openai/gpt-6.2-sol through the existing OpenRouter credential. Official provider documentation: OpenAI models https://developers.openai.com/api/docs/models, DeepSeek API https://api-docs.deepseek.com/, Z.ai API https://docs.z.ai/api-reference/introduction, Moonshot Kimi API https://platform.kimi.ai/docs/get-your-api-key.

Live verification on the owner PC: GPT-6.2 Sol through OpenRouter returned OPENAI_GPT_ROUTE_OK. The owner-PC environment currently has no direct OpenAI, DeepSeek, Z.ai, Moonshot, or Chainless environment keys; the configured direct routes will be skipped until their keys are stored. The Chainless uncensored model IDs likewise remain dormant until its one shared key is stored. The OpenRouter free fallback remains configured last.
