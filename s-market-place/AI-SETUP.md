# Switching on the chat AI (assistant, translate, smart replies)

Pick the company with **`AI_PROVIDER`** on Render (backend service > Environment), then add that company's key.

| `AI_PROVIDER` | Key variable | Default model (`CHAT_AI_MODEL` overrides) | Where to get a key |
|---|---|---|---|
| `anthropic` | `ANTHROPIC_API_KEY` (`sk-ant-…`) | `claude-haiku-5-5` | console.anthropic.com |
| `openai` | `OPENAI_API_KEY` | `gpt-4o-mini` | platform.openai.com |
| `gemini` | `GEMINI_API_KEY` | `gemini-2.0-flash` | aistudio.google.com |

- **Other companies:** anything that speaks the OpenAI format (Groq, OpenRouter, Together, DeepSeek…) works with `AI_PROVIDER=openai`, its key in `OPENAI_API_KEY`, `OPENAI_BASE_URL` (https only, e.g. `https://api.groq.com/openai/v1`) and its model name in `CHAT_AI_MODEL`.
- **Examples:** `AI_PROVIDER=gemini` + `GEMINI_API_KEY=…`; or `AI_PROVIDER=openai` + `OPENAI_API_KEY=…` + `CHAT_AI_MODEL=gpt-4o-mini`.
- If `AI_PROVIDER` is empty, Anthropic is used when `ANTHROPIC_API_KEY` is set (so old setups keep working).
- A chosen provider with no key is simply OFF. It never silently uses another company. The AI buttons then say "not set up yet" and the rest of chat works; smart replies fall back to built-in rules.
- Set a monthly spending limit in the provider's console. The backend already rate-limits AI calls per user and cuts message length.
