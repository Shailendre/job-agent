"""
BaseAgent — generic Claude tool_use loop.

Subclasses call register_tool() at init time, then run() to execute.
The loop continues until Claude emits stop_reason="end_turn" or
a registered tool sets _stop_requested=True (terminal tools).
"""
import asyncio
import logging
import random
from typing import Any, Callable

from anthropic import Anthropic, RateLimitError

logger = logging.getLogger(__name__)

_MAX_TRACE_TEXT = 500   # chars kept per text block when sending to Langfuse


def _sanitize_messages(messages: list) -> list:
    """Strip base64 image data and truncate long text before sending to Langfuse."""
    out = []
    for msg in messages:
        content = msg.get("content", "")
        if not isinstance(content, list):
            out.append(msg)
            continue
        safe = []
        for block in content:
            if not isinstance(block, dict):
                safe.append(block)
                continue
            if block.get("type") == "image":
                safe.append({"type": "image", "source": "<base64_stripped>"})
            elif block.get("type") == "tool_result":
                inner = block.get("content", [])
                safe_inner = []
                for ib in (inner if isinstance(inner, list) else []):
                    if isinstance(ib, dict) and ib.get("type") == "image":
                        safe_inner.append({"type": "image", "source": "<base64_stripped>"})
                    elif isinstance(ib, dict) and ib.get("type") == "text":
                        safe_inner.append({**ib, "text": ib["text"][:_MAX_TRACE_TEXT]})
                    else:
                        safe_inner.append(ib)
                safe.append({**block, "content": safe_inner})
            else:
                safe.append(block)
        out.append({**msg, "content": safe})
    return out


def _serialize_response(content) -> list:
    """Convert Anthropic response content blocks to plain dicts for Langfuse."""
    out = []
    for block in content:
        try:
            out.append(block.model_dump())
        except Exception:
            out.append({"type": "unknown", "text": str(block)[:200]})
    return out

MAX_ITERATIONS = 60
# Default model for agentic tool-use loops. Subclasses can override via the
# model= constructor parameter (e.g. JobScraperAgent uses Haiku for extraction).
MODEL = "claude-sonnet-4-6"
INTER_CALL_DELAY = 0.3   # seconds between consecutive API calls
MAX_RETRIES = 6           # max retry attempts on 429


def _summarise_inputs(name: str, inputs: dict) -> str:
    """Return a one-line summary of tool inputs for console logs."""
    if name == "pw_goto":
        return f"url={inputs.get('url', '')[:80]}"
    if name == "pw_fill_batch":
        fields = inputs.get("fields", [])
        summary = ", ".join(f"{f.get('selector','?')}={str(f.get('value',''))[:20]!r}" for f in fields[:5])
        return f"({len(fields)} fields)  {summary}{'...' if len(fields) > 5 else ''}"
    if name in ("pw_fill", "pw_select"):
        return f"selector={inputs.get('selector', '')!r}  value={str(inputs.get('value', ''))[:60]!r}"
    if name == "pw_click":
        return f"selector={inputs.get('selector', '')!r}"
    if name in ("pw_upload", "pw_upload_with_dialog"):
        return f"file={inputs.get('file_path', '')}"
    if name == "pw_extract_href":
        return f"selector={inputs.get('selector', '')!r}"
    if name in ("pw_screenshot", "pw_get_page_text", "pw_get_dom_snapshot",
                "pw_get_url", "pw_switch_to_new_tab"):
        return ""
    if name == "pw_scroll":
        return f"direction={inputs.get('direction', 'down')}  px={inputs.get('pixels', 500)}"
    # terminal tools
    if name in ("return_job_details", "application_done"):
        return "  ".join(f"{k}={str(v)[:40]!r}" for k, v in inputs.items() if k != "job_description")
    return str(inputs)[:120]


def _summarise_result(name: str, content: list) -> str:
    """Return a one-line summary of a tool result for console logs."""
    if not content:
        return "(empty)"
    first = content[0]
    if first.get("type") == "image":
        return "(screenshot)"
    text = first.get("text", "")
    if name == "pw_fill_batch":
        import json as _j
        try:
            d = _j.loads(text)
            return f"filled={d.get('filled')}  failed={d.get('failed')}"
        except Exception:
            return text[:80]
    if name == "pw_get_page_text":
        return f"({len(text)} chars of page text)"
    if name == "pw_get_dom_snapshot":
        import json as _json
        try:
            d = _json.loads(text)
            return f"({d.get('count', '?')} elements)"
        except Exception:
            return text[:80]
    return text[:120]


class BaseAgent:
    def __init__(self, system_prompt: str, model: str = MODEL):
        self._client = Anthropic()
        self._system = system_prompt
        self._model = model
        self._tool_defs: list[dict] = []
        self._executors: dict[str, Callable] = {}
        self._stop_requested = False
        self._current_iteration = 0
        self._lf_parent = None  # LangfuseSpan from orchestrator (optional)

    def register_tool(self, definition: dict, executor: Callable) -> None:
        """Register an Anthropic tool definition and its executor callable."""
        self._tool_defs.append(definition)
        self._executors[definition["name"]] = executor

    def set_langfuse_parent(self, parent_span) -> None:
        """Attach a Langfuse parent span so all LLM calls are recorded under it."""
        self._lf_parent = parent_span

    async def run(self, initial_message: str) -> str:
        """
        Run the tool_use loop until end_turn or terminal tool.
        Returns Claude's final text response.
        """
        self._stop_requested = False
        messages = [{"role": "user", "content": initial_message}]
        last_text = ""

        # Create a Langfuse span for the lifetime of this agent's run
        lf_span = None
        if self._lf_parent is not None:
            try:
                lf_span = self._lf_parent.start_observation(
                    name=self.__class__.__name__,
                    as_type="span",
                )
            except Exception:
                pass

        for iteration in range(MAX_ITERATIONS):
            self._current_iteration = iteration
            logger.info("[%s] iteration=%d  messages=%d", self.__class__.__name__, iteration, len(messages))

            if iteration > 0:
                await asyncio.sleep(INTER_CALL_DELAY)

            response = await self._call_with_retry(messages, lf_span=lf_span)

            # Surface any STEP: lines from LLM text to console clearly
            for block in response.content:
                if block.type == "text":
                    last_text = block.text
                    for line in block.text.splitlines():
                        line = line.strip()
                        if line.upper().startswith("STEP:") or line.upper().startswith("LOG:"):
                            logger.info("  ║ %s", line)
                        elif line:
                            logger.debug("[base_agent] llm: %s", line[:200])

            if response.stop_reason == "end_turn":
                break

            if response.stop_reason != "tool_use":
                logger.warning("[base_agent] unexpected stop_reason=%s", response.stop_reason)
                break

            # Append assistant turn
            messages.append({"role": "assistant", "content": response.content})

            # Execute every tool_use block and collect results
            tool_results = []
            for block in response.content:
                if block.type != "tool_use":
                    continue

                name = block.name
                inputs = block.input
                # Readable per-tool log: show tool name + key inputs, not the full blob
                _input_summary = _summarise_inputs(name, inputs)
                logger.info("  ├─ tool=%s  %s", name, _input_summary)

                result_content = await self._dispatch(name, inputs)

                # Log a short summary of the result
                _result_preview = _summarise_result(name, result_content)
                logger.info("  │  result: %s", _result_preview)

                if lf_span is not None:
                    try:
                        lf_span.create_event(
                            name=f"tool:{name}",
                            input=inputs,
                            output=result_content,
                        )
                    except Exception:
                        pass

                tool_results.append({
                    "type": "tool_result",
                    "tool_use_id": block.id,
                    "content": result_content,
                })

                if self._stop_requested:
                    logger.info("  └─ terminal tool called — stopping loop")
                    break

            messages.append({"role": "user", "content": tool_results})

            if self._stop_requested:
                break
        else:
            logger.warning("[base_agent] reached MAX_ITERATIONS=%d", MAX_ITERATIONS)

        if lf_span is not None:
            try:
                lf_span.end()
            except Exception:
                pass

        return last_text

    async def _call_with_retry(self, messages: list, lf_span=None) -> Any:
        """Call the Anthropic API with exponential backoff on 429 rate-limit errors."""
        agent = self.__class__.__name__
        iteration = getattr(self, "_current_iteration", "?")

        # Wrap system prompt and last tool def with cache_control so repeated
        # calls within the same agent run get cache hits on the static content.
        cached_system = [
            {"type": "text", "text": self._system, "cache_control": {"type": "ephemeral"}}
        ]
        if self._tool_defs:
            cached_tools = [
                *self._tool_defs[:-1],
                {**self._tool_defs[-1], "cache_control": {"type": "ephemeral"}},
            ]
        else:
            cached_tools = self._tool_defs

        lf_gen = None
        if lf_span is not None:
            try:
                lf_gen = lf_span.start_observation(
                    name=f"claude-iter{iteration}",
                    as_type="generation",
                    model=self._model,
                    model_parameters={"max_tokens": 8192},
                    input=_sanitize_messages(messages),
                )
            except Exception:
                pass

        for attempt in range(MAX_RETRIES):
            try:
                response = self._client.messages.create(
                    model=self._model,
                    max_tokens=8192,
                    system=cached_system,
                    tools=cached_tools,
                    messages=messages,
                )
                if lf_gen is not None:
                    try:
                        lf_gen.update(
                            output=_serialize_response(response.content),
                            usage_details={
                                "input": response.usage.input_tokens,
                                "output": response.usage.output_tokens,
                            },
                        )
                        lf_gen.end()
                    except Exception:
                        pass
                return response
            except RateLimitError:
                if attempt == MAX_RETRIES - 1:
                    logger.error(
                        "[%s] 429 rate limit — exhausted all %d retries at iteration=%s. "
                        "Check Anthropic usage dashboard for TPM/RPM limits.",
                        agent, MAX_RETRIES, iteration,
                    )
                    if lf_gen is not None:
                        try:
                            lf_gen.update(level="ERROR", status_message="Rate limit exhausted")
                            lf_gen.end()
                        except Exception:
                            pass
                    raise
                wait = (2 ** attempt) + random.uniform(0, 1)
                logger.warning(
                    "[%s] 429 rate limit at iteration=%s — waiting %.1fs (attempt %d/%d). "
                    "Cause: too many tokens/requests per minute on this API key.",
                    agent, iteration, wait, attempt + 1, MAX_RETRIES,
                )
                await asyncio.sleep(wait)

    async def _dispatch(self, name: str, inputs: dict) -> list[dict]:
        """
        Call the executor for the named tool and return a content block list
        suitable for inclusion in a tool_result message.

        Screenshots are returned as image content blocks; everything else as text.
        """
        executor = self._executors.get(name)
        if executor is None:
            err = f"No executor registered for tool '{name}'"
            logger.error("[base_agent] %s", err)
            return [{"type": "text", "text": err}]

        try:
            import asyncio, inspect
            if inspect.iscoroutinefunction(executor):
                result = await executor(**inputs)
            else:
                result = executor(**inputs)
                # Lambda wrappers around async functions return a coroutine — await it
                if inspect.iscoroutine(result):
                    result = await result
        except Exception as e:
            logger.exception("[base_agent] tool=%s raised %s", name, e)
            return [{"type": "text", "text": f"Tool error: {e}"}]

        # Screenshots get special treatment — pass image directly to Claude vision
        if name == "pw_screenshot" and "screenshot_b64" in result:
            return [
                {
                    "type": "image",
                    "source": {
                        "type": "base64",
                        "media_type": result.get("media_type", "image/png"),
                        "data": result["screenshot_b64"],
                    },
                },
                {"type": "text", "text": f"Screenshot saved to {result.get('saved_path', '')}"},
            ]

        import json
        return [{"type": "text", "text": json.dumps(result)}]
