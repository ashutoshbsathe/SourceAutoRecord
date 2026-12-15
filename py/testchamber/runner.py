"""Sandboxed bendycode extractor, executor, and TurnReport formatter."""

import ast
import builtins
import io
import math
import re
import signal
import threading
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass
from types import TracebackType
from typing import Any

import numpy as np

from .bendy import ActionError
from .bendy import ActionRecord
from .bendy import Bendy
from .bendy import Ledger
from .bendy import ObsCkpt
from .bendy import _HarnessAbort
from .bendy import _TurnStop
from .world import semantic_diff

TERMINAL_REASONS = frozenset({'SOLVED', 'DIED', 'BUDGET_EXHAUSTED', 'GIVE_UP'})
DEFAULT_MAX_LOADS_PER_SCRIPT = 1
DEFAULT_MAX_ACTIONS_PER_TURN = 2048
DEFAULT_TURN_TIMEOUT_S = 300.0
MAX_STDOUT_BYTES = 16_384

_BENDYCODE_FILENAME = '<bendycode>'
_BENDYCODE_BLOCK_RE = re.compile(r'```bendycode[ \t]*\r?\n(.*?)```', re.DOTALL)
_ALLOWED_IMPORTS = frozenset({'numpy', 'math'})
_SWEEP_TRACE_METHODS = frozenset({'look_at', 'raycast'})

_BASE_SAFE_BUILTINS: dict[str, Any] = {
    'None': None,
    'True': True,
    'False': False,
    'abs': abs,
    'all': all,
    'any': any,
    'bin': bin,
    'bool': bool,
    'bytes': bytes,
    'chr': chr,
    'complex': complex,
    'dict': dict,
    'divmod': divmod,
    'enumerate': enumerate,
    'filter': filter,
    'float': float,
    'format': format,
    'frozenset': frozenset,
    'hash': hash,
    'hex': hex,
    'id': id,
    'int': int,
    'isinstance': isinstance,
    'issubclass': issubclass,
    'iter': iter,
    'len': len,
    'list': list,
    'map': map,
    'max': max,
    'min': min,
    'next': next,
    'object': object,
    'oct': oct,
    'ord': ord,
    'pow': pow,
    'range': range,
    'repr': repr,
    'reversed': reversed,
    'round': round,
    'set': set,
    'slice': slice,
    'sorted': sorted,
    'str': str,
    'sum': sum,
    'tuple': tuple,
    'zip': zip,
    'Exception': Exception,
    'ActionError': ActionError,
    'AssertionError': AssertionError,
    'AttributeError': AttributeError,
    'IndexError': IndexError,
    'KeyError': KeyError,
    'LookupError': LookupError,
    'NameError': NameError,
    'RuntimeError': RuntimeError,
    'StopIteration': StopIteration,
    'TypeError': TypeError,
    'ValueError': ValueError,
    'ZeroDivisionError': ZeroDivisionError,
}


class SandboxError(Exception):
    """Raised when bendycode violates sandbox import or attribute rules."""

    def __init__(self, message: str, lineno: int | None = None):
        """Store violation message and offending line number."""
        self.lineno = lineno
        super().__init__(message)


class _TurnTimeout(BaseException):
    """Uncatchable alarm interrupting a bendycode turn that exceeds its time limit."""


@contextmanager
def _wall_clock_limit(seconds: float | None):
    """Arm SIGALRM for seconds on the main thread, restoring prior state on exit."""
    if (
        seconds is None
        or seconds <= 0
        or not hasattr(signal, 'SIGALRM')
        or threading.current_thread() is not threading.main_thread()
    ):
        yield
        return

    def _raise_timeout(_signum: int, _frame: Any) -> None:
        raise _TurnTimeout()

    prev_handler = signal.signal(signal.SIGALRM, _raise_timeout)
    signal.setitimer(signal.ITIMER_REAL, float(seconds))
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0.0)
        signal.signal(signal.SIGALRM, prev_handler)


@dataclass(frozen=True)
class TurnReport:
    """Structured outcome of executing one bendycode script turn."""

    turn: int
    stop_reason: str
    returned_early: bool
    stopped_at_line: int | None
    error_detail: str
    stdout: str
    trace: tuple[ActionRecord, ...]
    ckpts: tuple[ObsCkpt, ...]
    state_diff: str
    final_frame_png: bytes | None
    ledger: Ledger

    @property
    def is_terminal(self) -> bool:
        """True if this turn ended the episode."""
        return self.stop_reason in TERMINAL_REASONS

    def frames(self) -> list[tuple[str, bytes]]:
        """Return ordered (label, png_bytes) pairs captured during this turn."""
        out: list[tuple[str, bytes]] = []
        for ckpt in self.ckpts:
            if ckpt.frame_png is not None:
                out.append((ckpt.label, ckpt.frame_png))
        if self.final_frame_png is not None:
            out.append(('final', self.final_frame_png))
        return out

    def to_prompt_text(self) -> str:
        """Render the turn report into concise text for the next LLM user turn."""
        header = f'Turn {self.turn} | stop={self.stop_reason}'
        if self.stopped_at_line is not None:
            header += f' (line {self.stopped_at_line})'
        if self.error_detail:
            header += f' | {self.error_detail}'

        led = self.ledger
        lines = [
            header,
            f'Ledger: actions={led.total_actions} ticks={led.total_ticks} '
            f'rollbacks={led.rollbacks_used}/{led.max_rollbacks} '
            f'turns={led.total_turns}',
        ]

        if self.trace:
            lines.append('Trace:')
            i = 0
            while i < len(self.trace):
                if self.trace[i].ok and self.trace[i].method in _SWEEP_TRACE_METHODS:
                    j = i
                    while (
                        j < len(self.trace)
                        and self.trace[j].ok
                        and self.trace[j].method in _SWEEP_TRACE_METHODS
                    ):
                        j += 1
                    if j - i >= 4:
                        chunk = self.trace[i:j]
                        cnt = Counter(r.method for r in chunk)
                        ticks = sum(r.ticks for r in chunk)
                        summary = ', '.join(f'{k}×{v}' for k, v in cnt.most_common())
                        lines.append(
                            f'  [sweep] {summary} -> {len(chunk)} OK [{ticks}t]'
                        )
                        i = j
                        continue
                rec = self.trace[i]
                sym = 'OK' if rec.ok else 'ERR'
                detail = f' ({rec.detail})' if rec.detail else ''
                lines.append(
                    f'  {rec.method}({rec.args}) -> {sym} {rec.code}'
                    f'{detail} [{rec.ticks}t]'
                )
                i += 1

        if self.ckpts:
            lines.append('Checkpoints:')
            for ckpt in self.ckpts:
                img_tag = ' [frame]' if ckpt.frame_png is not None else ''
                lines.append(f'  [{ckpt.label} @t{ckpt.tick}{img_tag}]')
                for sub in ckpt.text.splitlines():
                    lines.append(f'    {sub}')

        if self.stdout.strip():
            lines.append('Stdout:')
            for sub in self.stdout.rstrip().splitlines():
                lines.append(f'  {sub}')

        lines.append('State diff:')
        for sub in self.state_diff.splitlines():
            lines.append(f'  {sub}')

        attached = [label for label, _ in self.frames()]
        if attached:
            lines.append(f'Frames attached: {", ".join(attached)}')
        return '\n'.join(lines)


def extract_bendycode(text: str) -> list[str]:
    """Extract all fenced ```bendycode ... ``` script blocks from model text."""
    return [m.group(1) for m in _BENDYCODE_BLOCK_RE.finditer(text)]


def _safe_import(
    name: str,
    globals_: dict[str, Any] | None = None,
    locals_: dict[str, Any] | None = None,
    fromlist: tuple[str, ...] = (),
    level: int = 0,
) -> Any:
    """Allow importing only numpy and math (plus their submodules)."""
    if level != 0:
        raise ImportError('relative imports are not allowed in bendycode')
    root = name.split('.', 1)[0]
    if root not in _ALLOWED_IMPORTS:
        raise ImportError(f'import of {name!r} is not allowed in bendycode')
    return builtins.__import__(name, globals_, locals_, fromlist, level)


def _validate_ast(code: str) -> ast.Module:
    """Parse bendycode and reject disallowed imports and private/dunder access."""
    tree = ast.parse(code, filename=_BENDYCODE_FILENAME, mode='exec')
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split('.', 1)[0]
                if root not in _ALLOWED_IMPORTS:
                    raise SandboxError(
                        f'import of {alias.name!r} is not allowed', node.lineno
                    )
        elif isinstance(node, ast.ImportFrom):
            if node.level != 0 or not node.module:
                raise SandboxError('relative imports are not allowed', node.lineno)
            root = node.module.split('.', 1)[0]
            if root not in _ALLOWED_IMPORTS:
                raise SandboxError(
                    f'import of {node.module!r} is not allowed', node.lineno
                )
        elif isinstance(node, ast.Attribute):
            if node.attr.startswith('_'):
                raise SandboxError(
                    f'access to private attribute {node.attr!r} is not allowed',
                    node.lineno,
                )
        elif isinstance(node, ast.Name):
            if node.id.startswith('__'):
                raise SandboxError(
                    f'access to dunder name {node.id!r} is not allowed', node.lineno
                )
    return tree


def _line_from_tb(tb: TracebackType | None) -> int | None:
    """Find the deepest line number originating inside <bendycode>."""
    lineno: int | None = None
    cur = tb
    while cur is not None:
        if cur.tb_frame.f_code.co_filename == _BENDYCODE_FILENAME:
            lineno = cur.tb_lineno
        cur = cur.tb_next
    return lineno


def _truncate_stdout(text: str) -> str:
    """Cap captured stdout to MAX_STDOUT_BYTES UTF-8 bytes."""
    raw = text.encode('utf-8')
    if len(raw) <= MAX_STDOUT_BYTES:
        return text
    suffix = '...(stdout truncated)'
    cut = raw[: MAX_STDOUT_BYTES - len(suffix)].decode('utf-8', errors='ignore')
    return cut + suffix


def run_turn(
    bendy: Bendy,
    code: str,
    *,
    max_loads_per_script: int = DEFAULT_MAX_LOADS_PER_SCRIPT,
    max_actions_per_turn: int | None = DEFAULT_MAX_ACTIONS_PER_TURN,
    turn_timeout_s: float | None = DEFAULT_TURN_TIMEOUT_S,
) -> TurnReport:
    """Execute one bendycode script in a restricted sandbox and return TurnReport."""
    before_snap = bendy.world
    bendy.begin_turn(
        max_loads=max_loads_per_script,
        max_actions=max_actions_per_turn,
    )

    stdout_buf = io.StringIO()

    def _safe_print(*args: Any, **kwargs: Any) -> None:
        kwargs.pop('file', None)
        builtins.print(*args, file=stdout_buf, **kwargs)

    safe_builtins = dict(_BASE_SAFE_BUILTINS)
    safe_builtins['__import__'] = _safe_import
    safe_builtins['print'] = _safe_print

    namespace: dict[str, Any] = {
        '__builtins__': safe_builtins,
        'bendy': bendy,
        'np': np,
        'math': math,
    }

    stop_reason = 'COMPLETED'
    returned_early = False
    stopped_at_line: int | None = None
    error_detail = ''

    try:
        tree = _validate_ast(code)
        compiled = compile(tree, _BENDYCODE_FILENAME, 'exec')
        with _wall_clock_limit(turn_timeout_s):
            exec(compiled, namespace, namespace)  # noqa: S102
    except _TurnTimeout as exc:
        stop_reason = 'TURN_TIMEOUT'
        returned_early = True
        stopped_at_line = _line_from_tb(exc.__traceback__)
        error_detail = f'turn exceeded {turn_timeout_s:g}s wall-clock limit'
    except _HarnessAbort as abort:
        stop_reason = abort.stop_reason
        returned_early = True
        stopped_at_line = _line_from_tb(abort.__traceback__)
        error_detail = abort.detail
    except _TurnStop as halt:
        stop_reason = halt.stop_reason
        returned_early = True
        stopped_at_line = _line_from_tb(halt.__traceback__)
        error_detail = halt.detail
    except ActionError as exc:
        stop_reason = 'ACTION_ERROR'
        returned_early = True
        stopped_at_line = _line_from_tb(exc.__traceback__)
        error_detail = str(exc)
    except SandboxError as exc:
        stop_reason = 'SCRIPT_ERROR'
        returned_early = True
        stopped_at_line = exc.lineno
        error_detail = f'SandboxError: {exc}'
    except SyntaxError as exc:
        stop_reason = 'SCRIPT_ERROR'
        returned_early = True
        stopped_at_line = exc.lineno
        error_detail = f'SyntaxError: {exc.msg}'
    except Exception as exc:
        stop_reason = 'SCRIPT_ERROR'
        returned_early = True
        stopped_at_line = _line_from_tb(exc.__traceback__)
        error_detail = f'{type(exc).__name__}: {exc}'

    # Honor latched terminal abort or turn stop even if user code tried bare `except:`.
    if bendy.terminal_abort is not None and stop_reason not in TERMINAL_REASONS:
        stop_reason = bendy.terminal_abort.stop_reason
        returned_early = True
        error_detail = bendy.terminal_abort.detail
    elif bendy.turn_stop is not None and stop_reason != bendy.turn_stop.stop_reason:
        stop_reason = bendy.turn_stop.stop_reason
        returned_early = True
        error_detail = bendy.turn_stop.detail

    final_frame_png = None if bendy.frame_is_fresh else bendy.capture_frame_png()

    bendy.ledger.total_turns += 1
    after_snap = bendy.world

    return TurnReport(
        turn=bendy.ledger.total_turns,
        stop_reason=stop_reason,
        returned_early=returned_early,
        stopped_at_line=stopped_at_line,
        error_detail=error_detail,
        stdout=_truncate_stdout(stdout_buf.getvalue()),
        trace=bendy.turn_trace,
        ckpts=bendy.turn_ckpts,
        state_diff=semantic_diff(before_snap, after_snap),
        final_frame_png=final_frame_png,
        ledger=bendy.ledger.copy(),
    )
