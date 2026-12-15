"""Minimal open-loop conversation driver and JSONL trajectory logger."""

import base64
import json
import re
import time
from collections.abc import Callable
from collections.abc import Sequence
from dataclasses import asdict
from dataclasses import dataclass
from dataclasses import field
from pathlib import Path
from typing import Any
from typing import Protocol

from .bendy import Bendy
from .bendy import Ledger
from .runner import DEFAULT_MAX_ACTIONS_PER_TURN
from .runner import DEFAULT_MAX_LOADS_PER_SCRIPT
from .runner import DEFAULT_TURN_TIMEOUT_S
from .runner import TurnReport
from .runner import extract_bendycode
from .runner import run_turn

DEFAULT_SKILL_PATH = (
    Path(__file__).resolve().parents[2] / '.agents' / 'skills' / 'bendy' / 'SKILL.md'
)

_NUDGE_PROMPT = (
    'No ```bendycode``` block was found in your reply. Emit a fenced '
    '```bendycode ... ``` Python script using `bendy` and `np` to inspect or '
    'act in the chamber.'
)
_NUDGE_PROMPT_WITH_GIVE_UP = (
    'No ```bendycode``` block was found in your reply. Emit a fenced '
    '```bendycode ... ``` Python script using `bendy` and `np` to inspect or '
    "act in the chamber, or call `bendy.give_up('reason')` if stuck."
)


_FRONTMATTER_RE = re.compile(r'\A---\r?\n.*?\r?\n---\r?\n*', re.DOTALL)


@dataclass(frozen=True)
class ModelReply:
    """One model response returned by a ChatBackend."""

    text: str
    thinking: str = ''
    usage: dict[str, int] = field(default_factory=dict)
    events: tuple[dict[str, Any], ...] = ()


class ChatBackend(Protocol):
    """Pluggable single-conversation chat backend."""

    def send(
        self,
        text: str,
        images: Sequence[tuple[str, bytes]] = (),
        *,
        system: str | None = None,
    ) -> ModelReply | str:
        """Send one user turn (text + labeled PNG bytes) and return the model reply."""
        ...


@dataclass(frozen=True)
class EpisodeResult:
    """Final outcome of an open-loop TestChamber episode."""

    stop_reason: str
    turns: int
    ledger: Ledger
    reports: tuple[TurnReport, ...]
    trajectory_path: Path | None


def load_skill_prompt(skill_path: str | Path | None = None) -> str:
    """Load the portable SKILL.md instruction text without YAML frontmatter."""
    path = Path(skill_path) if skill_path is not None else DEFAULT_SKILL_PATH
    raw = path.read_text(encoding='utf-8')
    return _FRONTMATTER_RE.sub('', raw, count=1)


def _normalize_reply(raw: ModelReply | str) -> ModelReply:
    """Wrap a plain string reply into a ModelReply."""
    if isinstance(raw, ModelReply):
        return raw
    return ModelReply(text=str(raw))


def _serialize_report(
    report: TurnReport,
    reply: ModelReply,
    code: str,
    *,
    prompt_text: str = '',
    embed_frames_b64: bool = False,
) -> dict[str, Any]:
    """Convert one executed turn into a JSON-serializable trajectory record."""
    ckpts = []
    for c in report.ckpts:
        entry: dict[str, Any] = {
            'label': c.label,
            'tick': c.tick,
            'text': c.text,
            'frame_bytes': len(c.frame_png) if c.frame_png is not None else 0,
        }
        if embed_frames_b64 and c.frame_png is not None:
            entry['frame_b64'] = base64.b64encode(c.frame_png).decode('ascii')
        ckpts.append(entry)

    record: dict[str, Any] = {
        'type': 'turn',
        'turn': report.turn,
        'prompt_text': prompt_text,
        'raw_reply': reply.text,
        'thinking': reply.thinking,
        'sdk_events': list(reply.events),
        'usage': dict(reply.usage),
        'code': code,
        'stop_reason': report.stop_reason,
        'returned_early': report.returned_early,
        'stopped_at_line': report.stopped_at_line,
        'error_detail': report.error_detail,
        'stdout': report.stdout,
        'trace': [asdict(r) for r in report.trace],
        'ckpts': ckpts,
        'state_diff': report.state_diff,
        'final_frame_bytes': (
            len(report.final_frame_png) if report.final_frame_png is not None else 0
        ),
        'ledger': asdict(report.ledger),
    }
    if embed_frames_b64 and report.final_frame_png is not None:
        record['final_frame_b64'] = base64.b64encode(report.final_frame_png).decode(
            'ascii'
        )
    return record


def run_episode(
    bendy: Bendy,
    backend: ChatBackend,
    *,
    map_name: str = '',
    obs_mode: str = 'global',
    max_turns: int = 20,
    max_nudges_per_turn: int = 2,
    max_loads_per_script: int = DEFAULT_MAX_LOADS_PER_SCRIPT,
    max_actions_per_turn: int | None = DEFAULT_MAX_ACTIONS_PER_TURN,
    turn_timeout_s: float | None = DEFAULT_TURN_TIMEOUT_S,
    skill_prompt: str | None = None,
    trajectory_path: str | Path | None = None,
    start_episode: bool = True,
    embed_frames_b64: bool = False,
    meta: dict[str, Any] | None = None,
    on_turn: Callable[[TurnReport, ModelReply], None] | None = None,
) -> EpisodeResult:
    """Drive one TestChamber episode open-loop until solved, aborted, or capped."""
    t0 = time.monotonic()
    system_text = load_skill_prompt() if skill_prompt is None else skill_prompt
    if start_episode:
        bendy.start_episode(map_name=map_name, obs_mode=obs_mode, copy_pixels=True)

    initial_png = bendy.capture_frame_png()
    initial_summary = bendy.scene_summary()
    solvable_note = (
        ''
        if bendy.allow_give_up
        else 'This benchmark chamber is verified solvable (`give_up` is disabled).\n'
    )
    nudge_prompt = _NUDGE_PROMPT_WITH_GIVE_UP if bendy.allow_give_up else _NUDGE_PROMPT
    initial_prompt = (
        f'Episode started (map={map_name or "<current>"}, obs_mode={obs_mode}).\n'
        f'{solvable_note}'
        f'Initial observation:\n{initial_summary}\n\n'
        'Write a ```bendycode``` script to inspect or solve the chamber.'
    )
    initial_images = [('initial', initial_png)] if initial_png is not None else []

    traj_path = Path(trajectory_path) if trajectory_path is not None else None
    traj_file = None
    if traj_path is not None:
        traj_path.parent.mkdir(parents=True, exist_ok=True)
        traj_file = traj_path.open('w', encoding='utf-8')

    def _log(record: dict[str, Any]) -> None:
        if traj_file is not None:
            traj_file.write(json.dumps(record, sort_keys=True, default=str) + '\n')
            traj_file.flush()

    reports: list[TurnReport] = []
    stop_reason = 'TURN_LIMIT'

    effective_system_fn = getattr(backend, 'effective_system', None)
    logged_system = (
        effective_system_fn(system_text)
        if callable(effective_system_fn)
        else system_text
    )

    try:
        _log(
            {
                'type': 'header',
                'map_name': map_name,
                'obs_mode': obs_mode,
                'max_turns': max_turns,
                'max_rollbacks': bendy.ledger.max_rollbacks,
                'allow_give_up': bendy.allow_give_up,
                'meta': dict(meta) if meta else {},
                'physics': asdict(bendy.physics),
                'system_prompt': logged_system,
                'initial_prompt': initial_prompt,
                'initial_summary': initial_summary,
                'initial_frame_bytes': (
                    len(initial_png) if initial_png is not None else 0
                ),
            }
        )

        cur_prompt_text = initial_prompt
        reply = _normalize_reply(
            backend.send(cur_prompt_text, initial_images, system=system_text)
        )

        for turn_idx in range(1, max_turns + 1):
            blocks = [b for b in extract_bendycode(reply.text) if b.strip()]
            nudges = 0
            while not blocks and nudges < max_nudges_per_turn:
                nudges += 1
                _log(
                    {
                        'type': 'nudge',
                        'turn': turn_idx,
                        'attempt': nudges,
                        'raw_reply': reply.text,
                    }
                )
                cur_prompt_text = nudge_prompt
                reply = _normalize_reply(backend.send(cur_prompt_text, ()))
                blocks = [b for b in extract_bendycode(reply.text) if b.strip()]

            if not blocks:
                stop_reason = 'NO_CODE'
                _log(
                    {
                        'type': 'no_code',
                        'turn': turn_idx,
                        'raw_reply': reply.text,
                    }
                )
                break

            code = blocks[-1]
            report = run_turn(
                bendy,
                code,
                max_loads_per_script=max_loads_per_script,
                max_actions_per_turn=max_actions_per_turn,
                turn_timeout_s=turn_timeout_s,
            )
            reports.append(report)
            _log(
                _serialize_report(
                    report,
                    reply,
                    code,
                    prompt_text=cur_prompt_text,
                    embed_frames_b64=embed_frames_b64,
                )
            )
            if on_turn is not None:
                on_turn(report, reply)

            if report.is_terminal:
                stop_reason = report.stop_reason
                break
            if turn_idx >= max_turns:
                stop_reason = 'TURN_LIMIT'
                break

            cur_prompt_text = report.to_prompt_text()
            reply = _normalize_reply(backend.send(cur_prompt_text, report.frames()))

        _log(
            {
                'type': 'summary',
                'stop_reason': stop_reason,
                'turns': len(reports),
                'wall_time_s': round(time.monotonic() - t0, 3),
                'ledger': asdict(bendy.ledger),
            }
        )
    finally:
        if traj_file is not None:
            traj_file.close()

    return EpisodeResult(
        stop_reason=stop_reason,
        turns=len(reports),
        ledger=bendy.ledger.copy(),
        reports=tuple(reports),
        trajectory_path=traj_path,
    )
