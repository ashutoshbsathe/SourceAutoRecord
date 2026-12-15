"""Google Antigravity SDK ChatBackend for TestChamber open-loop episodes."""

import asyncio
import os
import tempfile
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from google.antigravity import Agent
from google.antigravity import LocalAgentConfig
from google.antigravity import from_bytes
from google.antigravity import types
from google.antigravity.hooks import policy

from .driver import ModelReply

_SCRATCHPAD_TOOLS = [
    types.BuiltinTools.LIST_DIR,
    types.BuiltinTools.SEARCH_DIR,
    types.BuiltinTools.FIND_FILE,
    types.BuiltinTools.VIEW_FILE,
    types.BuiltinTools.CREATE_FILE,
    types.BuiltinTools.EDIT_FILE,
]

_SCRATCHPAD_NOTE = (
    '\n\n## Scratchpad Workspace\n'
    'Your workspace directory is an isolated scratchpad where you may keep '
    'notes, maps, or geometry plans across turns using file tools. '
    'Every turn MUST end with a fenced ```bendycode ... ``` block in your '
    'reply to execute actions in Portal 2.\n'
)

_THINKING_LEVELS: dict[str, types.ThinkingLevel | None] = {
    'none': None,
    'minimal': types.ThinkingLevel.MINIMAL,
    'low': types.ThinkingLevel.LOW,
    'medium': types.ThinkingLevel.MEDIUM,
    'high': types.ThinkingLevel.HIGH,
    'extra_high': types.ThinkingLevel.EXTRA_HIGH,
}


def build_agent_config(
    *,
    system_instructions: str,
    scratch_dir: Path,
    app_data_dir: Path,
    model: str | None = None,
    api_key: str | None = None,
    thinking_level: str = 'low',
    compaction_threshold: int | None = None,
) -> LocalAgentConfig:
    """Build an isolated LocalAgentConfig for one TestChamber episode."""
    if thinking_level not in _THINKING_LEVELS:
        valid = ', '.join(_THINKING_LEVELS)
        raise ValueError(f'unknown thinking_level {thinking_level!r} (use: {valid})')

    kwargs: dict[str, Any] = {
        'system_instructions': system_instructions,
        'workspaces': [str(scratch_dir.resolve())],
        'app_data_dir': str(app_data_dir.resolve()),
        'capabilities': types.CapabilitiesConfig(
            enabled_tools=list(_SCRATCHPAD_TOOLS),
            enable_subagents=False,
        ),
        'policies': [policy.deny('run_command'), policy.allow_all()],
        'retry_config': types.RetryConfig(
            api_retry=types.RetryConfig.benchmark().api_retry,
            model_output_retry=types.ModelOutputRetryConfig(max_retries=5),
        ),
    }
    if model:
        kwargs['model'] = model
    if api_key:
        kwargs['api_key'] = api_key
    if compaction_threshold is not None:
        kwargs['compaction_config'] = types.CompactionConfig(
            token_threshold=compaction_threshold
        )

    return LocalAgentConfig(**kwargs).eval(
        thinking_level=_THINKING_LEVELS[thinking_level]
    )


_MAX_TOOL_RESULT_CHARS = 4096


def _clip(value: Any, limit: int = _MAX_TOOL_RESULT_CHARS) -> str:
    text = '' if value is None else str(value)
    if len(text) <= limit:
        return text
    return text[:limit] + f' ...({len(text) - limit} chars truncated)'


def _serialize_events(chunks: Sequence[Any]) -> tuple[dict[str, Any], ...]:
    """Build chronological brain/tool events from resolved SDK stream chunks."""
    events: list[dict[str, Any]] = []
    for c in chunks:
        if isinstance(c, types.Thought):
            if events and events[-1]['kind'] == 'thought':
                events[-1]['text'] += c.text
            else:
                events.append({'kind': 'thought', 'step': c.step_index, 'text': c.text})
        elif isinstance(c, types.Text):
            if events and events[-1]['kind'] == 'text':
                events[-1]['text'] += c.text
            else:
                events.append({'kind': 'text', 'step': c.step_index, 'text': c.text})
        elif isinstance(c, types.ToolCall):
            events.append(
                {
                    'kind': 'tool_call',
                    'name': c.name,
                    'args': c.args,
                    'id': c.id,
                    'step_id': c.step_id,
                }
            )
        elif isinstance(c, types.ToolResult):
            events.append(
                {
                    'kind': 'tool_result',
                    'name': c.name,
                    'id': c.id,
                    'step_id': c.step_id,
                    'result': _clip(c.result),
                    'error': _clip(c.error) if c.error else '',
                    'exception': _clip(c.exception) if c.exception else '',
                }
            )
    return tuple(events)


def _usage_dict(usage: types.UsageMetadata | None) -> dict[str, int]:
    """Convert UsageMetadata to a plain JSON-serializable int dict."""
    if usage is None:
        return {}
    return {
        'prompt_tokens': int(usage.prompt_token_count or 0),
        'cached_tokens': int(usage.cached_content_token_count or 0),
        'output_tokens': int(usage.candidates_token_count or 0),
        'thinking_tokens': int(usage.thoughts_token_count or 0),
        'total_tokens': int(usage.total_token_count or 0),
    }


class AntigravityBackend:
    """Persistent Antigravity SDK conversation implementing driver.ChatBackend."""

    def __init__(
        self,
        *,
        work_dir: str | Path | None = None,
        model: str | None = None,
        api_key: str | None = None,
        thinking_level: str = 'low',
        compaction_threshold: int | None = None,
        scratchpad_note: bool = True,
        api_timeout_s: float | None = 300.0,
    ) -> None:
        """Configure an isolated Antigravity agent session."""
        load_dotenv()
        self._model = model or None
        self._api_key = api_key or os.environ.get('GEMINI_API_KEY') or None
        self._thinking_level = thinking_level
        self._compaction_threshold = compaction_threshold
        self._scratchpad_note = scratchpad_note
        self._api_timeout_s = api_timeout_s

        self._temp_dir: tempfile.TemporaryDirectory[str] | None = None
        if work_dir is None:
            self._temp_dir = tempfile.TemporaryDirectory(prefix='testchamber_agy_')
            base = Path(self._temp_dir.name)
        else:
            base = Path(work_dir).resolve()
        self.scratch_dir = base / 'scratch'
        self.app_data_dir = base / 'app_data'
        self.scratch_dir.mkdir(parents=True, exist_ok=True)
        self.app_data_dir.mkdir(parents=True, exist_ok=True)

        self._loop = asyncio.new_event_loop()
        self._agent: Agent | None = None

    def __enter__(self) -> 'AntigravityBackend':
        """Enter context manager."""
        return self

    def __exit__(self, *_exc: object) -> None:
        """Tear down agent connection and event loop."""
        self.close()

    def effective_system(self, system: str | None) -> str:
        """Return the exact system instructions sent to the Antigravity SDK."""
        return (system or '') + (_SCRATCHPAD_NOTE if self._scratchpad_note else '')

    async def _ensure_started(self, system: str | None) -> Agent:
        if self._agent is not None:
            return self._agent
        instructions = self.effective_system(system)
        cfg = build_agent_config(
            system_instructions=instructions,
            scratch_dir=self.scratch_dir,
            app_data_dir=self.app_data_dir,
            model=self._model,
            api_key=self._api_key,
            thinking_level=self._thinking_level,
            compaction_threshold=self._compaction_threshold,
        )
        agent = Agent(config=cfg)
        await agent.__aenter__()
        self._agent = agent
        return agent

    async def _send_async(
        self,
        text: str,
        images: Sequence[tuple[str, bytes]],
        system: str | None,
    ) -> ModelReply:
        agent = await self._ensure_started(system)
        parts: list[Any] = [text]
        for label, png_bytes in images:
            parts.append(from_bytes(png_bytes, 'image/png', description=label))
        prompt: Any = parts if len(parts) > 1 else text

        async def _call() -> tuple[Any, list[Any]]:
            response = await agent.chat(prompt)
            return response, await response.resolve()

        try:
            if self._api_timeout_s is not None and self._api_timeout_s > 0:
                response, chunks = await asyncio.wait_for(
                    _call(), timeout=self._api_timeout_s
                )
            else:
                response, chunks = await _call()
        except TimeoutError:
            try:
                await agent.conversation.cancel()
            except Exception:
                pass
            raise TimeoutError(
                f'Antigravity API turn timed out after {self._api_timeout_s:.0f}s'
            ) from None

        reply_text = ''.join(c.text for c in chunks if isinstance(c, types.Text))
        thinking = ''.join(c.text for c in chunks if isinstance(c, types.Thought))
        return ModelReply(
            text=reply_text,
            thinking=thinking,
            usage=_usage_dict(response.usage_metadata),
            events=_serialize_events(chunks),
        )

    def send(
        self,
        text: str,
        images: Sequence[tuple[str, bytes]] = (),
        *,
        system: str | None = None,
    ) -> ModelReply:
        """Send one multimodal user turn and return text, thoughts, and usage."""
        return self._loop.run_until_complete(self._send_async(text, images, system))

    def close(self) -> None:
        """Close the underlying Antigravity agent session and event loop."""
        try:
            if self._agent is not None:
                self._loop.run_until_complete(self._agent.__aexit__(None, None, None))
                self._agent = None
        finally:
            if not self._loop.is_closed():
                self._loop.close()
            if self._temp_dir is not None:
                self._temp_dir.cleanup()
                self._temp_dir = None
