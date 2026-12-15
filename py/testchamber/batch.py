"""Minimal resumable parallel batch eval runner over persistent Portal 2 instances.

Usage:
    PYTHONPATH=py uv run python -m testchamber.batch \
        --maps suite.json --k 4 --workers 8 --obs-mode egocentric \
        --run-dir runs/sweep_ego_low
"""

import argparse
import json
import multiprocessing as mp
import os
import queue
import re
import shutil
import signal
import sys
import time
from dataclasses import asdict
from dataclasses import replace
from pathlib import Path
from typing import Any

from game_launcher import DEFAULT_GAME_ARGS
from game_launcher import DEFAULT_GAMESCOPE_ARGS
from game_launcher import DEFAULT_STAGGER_DELAY
from game_launcher import GameInstance
from game_launcher import get_instance_specific_args
from p2harness import P2Harness

from .eval import EvalConfig
from .eval import _git_sha
from .eval import add_eval_args
from .eval import run_single_episode
from .smoke import wait_for_handshake
from .world import PhysicsConstants

_SLUG_RE = re.compile(r'[^A-Za-z0-9_-]+')


def slugify_map(name: str) -> str:
    """Convert a map path into a filesystem-safe directory slug."""
    return _SLUG_RE.sub('_', name).strip('_') or 'map'


def load_map_entries(spec: str) -> list[dict[str, Any]]:
    """Load map entries from a JSON suite, newline-delimited txt, or comma list."""
    path = Path(spec)
    if path.is_file():
        if path.suffix.lower() == '.json':
            raw = json.loads(path.read_text(encoding='utf-8'))
            items = raw['maps'] if isinstance(raw, dict) and 'maps' in raw else raw
            entries = []
            for item in items:
                if isinstance(item, str):
                    entries.append({'map': item, 'id': slugify_map(item)})
                else:
                    m = item['map']
                    entries.append({**item, 'id': item.get('id') or slugify_map(m)})
            return entries
        lines = [
            ln.strip()
            for ln in path.read_text(encoding='utf-8').splitlines()
            if ln.strip() and not ln.strip().startswith('#')
        ]
        return [{'map': ln, 'id': slugify_map(ln)} for ln in lines]
    names = [s.strip() for s in spec.split(',') if s.strip()]
    return [{'map': n, 'id': slugify_map(n)} for n in names]


def is_job_done(ep_dir: Path) -> bool:
    """Return True if an episode directory already holds a completed result.json."""
    res_path = ep_dir / 'result.json'
    if not res_path.is_file():
        return False
    try:
        data = json.loads(res_path.read_text(encoding='utf-8'))
        return data.get('status') == 'done'
    except Exception:
        return False


def _write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + '.tmp')
    tmp.write_text(json.dumps(payload, indent=2, sort_keys=True) + '\n', 'utf-8')
    os.replace(tmp, path)


def _boot_instance(
    instance_id: int,
    log_dir: Path,
    boot_timeout: float,
    stagger_s: float,
    boot_lock: Any,
    last_boot: Any,
) -> tuple[GameInstance, P2Harness, PhysicsConstants]:
    """Start one staggered Portal 2 instance and complete its gRPC handshake."""
    log_dir.mkdir(parents=True, exist_ok=True)
    instance = GameInstance(
        instance_id=instance_id,
        gamescope_args=DEFAULT_GAMESCOPE_ARGS.copy(),
        game_args=DEFAULT_GAME_ARGS.copy() + get_instance_specific_args(instance_id),
        log_file_path=str(log_dir / f'instance_{instance_id}.log'),
    )
    with boot_lock:
        wait_s = stagger_s - (time.monotonic() - last_boot.value)
        if last_boot.value > 0 and wait_s > 0:
            time.sleep(wait_s)
        instance.start()
        last_boot.value = time.monotonic()

    harness = P2Harness(address=f'localhost:{50000 + instance_id}')
    try:
        hs = wait_for_handshake(harness, instance, boot_timeout)
        pb_phys = hs.physics if hs.HasField('physics') else None
        return instance, harness, PhysicsConstants.from_proto(pb_phys)
    except Exception:
        harness.close()
        instance.stop()
        raise


def _teardown(instance: GameInstance | None, harness: P2Harness | None) -> None:
    if harness is not None:
        harness.close()
    if instance is not None:
        instance.stop()


def _worker_main(
    instance_id: int,
    job_queue: Any,
    run_dir: Path,
    base_cfg: EvalConfig,
    boot_timeout: float,
    stagger_s: float,
    recycle_every: int,
    infra_retries: int,
    keep_saves: bool,
    boot_lock: Any,
    last_boot: Any,
) -> None:
    """Persistent worker owning one Portal 2 instance across queued episodes."""
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    log_dir = run_dir / 'logs'
    instance: GameInstance | None = None
    harness: P2Harness | None = None
    phys: PhysicsConstants | None = None
    eps_on_proc = 0

    def ensure_ready(force_restart: bool = False) -> tuple[P2Harness, PhysicsConstants]:
        nonlocal instance, harness, phys, eps_on_proc
        dead = instance is None or not instance.is_alive()
        stale = recycle_every > 0 and eps_on_proc >= recycle_every
        if force_restart or dead or stale or harness is None or phys is None:
            _teardown(instance, harness)
            instance, harness, phys = _boot_instance(
                instance_id, log_dir, boot_timeout, stagger_s, boot_lock, last_boot
            )
            eps_on_proc = 0
        return harness, phys

    try:
        while True:
            try:
                entry, trial = job_queue.get_nowait()
            except queue.Empty:
                break

            slug = entry['id']
            ep_dir = run_dir / 'episodes' / f'{slug}__t{trial}'
            if is_job_done(ep_dir):
                continue

            cfg = replace(base_cfg, map_name=entry['map'])
            last_err = ''
            for attempt in range(1, infra_retries + 2):
                if ep_dir.exists():
                    shutil.rmtree(ep_dir, ignore_errors=True)
                t0 = time.monotonic()
                try:
                    h, p = ensure_ready(force_restart=attempt > 1)
                    res, total_tokens = run_single_episode(
                        h, p, ep_dir, cfg, instance_id=instance_id, quiet=True
                    )
                    eps_on_proc += 1
                    elapsed = round(time.monotonic() - t0, 2)
                    if not keep_saves:
                        shutil.rmtree(ep_dir / 'saves', ignore_errors=True)
                    _write_json_atomic(
                        ep_dir / 'result.json',
                        {
                            'status': 'done',
                            'map': entry['map'],
                            'id': slug,
                            'tier': entry.get('tier', ''),
                            'trial': trial,
                            'instance_id': instance_id,
                            'stop_reason': res.stop_reason,
                            'turns': res.turns,
                            'total_tokens': total_tokens,
                            'wall_time_s': elapsed,
                            'ledger': asdict(res.ledger),
                        },
                    )
                    print(
                        f'[inst {instance_id}] {slug} t{trial}: '
                        f'{res.stop_reason} ({res.turns}t, '
                        f'{res.ledger.total_ticks}tk, {total_tokens} tok, '
                        f'{elapsed:.1f}s)',
                        flush=True,
                    )
                    last_err = ''
                    break
                except Exception as exc:
                    last_err = f'{type(exc).__name__}: {exc}'
                    print(
                        f'[inst {instance_id}] {slug} t{trial} infra error '
                        f'(attempt {attempt}/{infra_retries + 1}): {last_err}',
                        flush=True,
                    )
                    _teardown(instance, harness)
                    instance = harness = phys = None

            if last_err:
                _write_json_atomic(
                    ep_dir / 'result.json',
                    {
                        'status': 'infra_error',
                        'map': entry['map'],
                        'id': slug,
                        'tier': entry.get('tier', ''),
                        'trial': trial,
                        'instance_id': instance_id,
                        'error': last_err,
                    },
                )
    finally:
        _teardown(instance, harness)


def build_parser() -> argparse.ArgumentParser:
    """Build CLI argument parser for testchamber.batch."""
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        '--maps',
        required=True,
        help='suite .json, newline .txt, or comma-separated map paths',
    )
    parser.add_argument('--run-dir', required=True, help='output directory for sweep')
    parser.add_argument(
        '--k', type=int, default=4, help='independent trials per map (default: 4)'
    )
    parser.add_argument(
        '--workers',
        type=int,
        default=8,
        help='parallel Portal 2 instances (default: 8)',
    )
    parser.add_argument(
        '--base-instance',
        type=int,
        default=0,
        help='starting instance_id offset (default: 0)',
    )
    parser.add_argument(
        '--stagger',
        type=float,
        default=float(DEFAULT_STAGGER_DELAY),
        help='seconds between consecutive Portal 2 instance boots',
    )
    parser.add_argument(
        '--boot-timeout',
        type=float,
        default=180.0,
        help='Portal 2 boot handshake timeout in seconds',
    )
    parser.add_argument(
        '--recycle-every',
        type=int,
        default=15,
        help='restart each Portal 2 process after N episodes (0 = never)',
    )
    parser.add_argument(
        '--infra-retries',
        type=int,
        default=2,
        help='retries per episode on game/API crash (default: 2)',
    )
    parser.add_argument(
        '--keep-saves',
        action='store_true',
        help='retain .p2sav files after completed episodes (pruned by default)',
    )
    add_eval_args(parser)
    return parser


def main(argv: list[str] | None = None) -> int:
    """CLI entry point for launching or resuming a parallel batch eval sweep."""
    args = build_parser().parse_args(argv)
    entries = load_map_entries(args.maps)
    if not entries:
        sys.exit('no maps loaded from --maps')

    run_dir = Path(args.run_dir).resolve()
    run_dir.mkdir(parents=True, exist_ok=True)
    base_cfg = EvalConfig.from_args(args, map_name='')

    _write_json_atomic(
        run_dir / 'manifest.json',
        {
            'maps': entries,
            'k': args.k,
            'workers': args.workers,
            'git_sha': _git_sha(),
            'config': asdict(base_cfg),
        },
    )

    pending = [
        (entry, trial)
        for entry in entries
        for trial in range(args.k)
        if not is_job_done(run_dir / 'episodes' / f'{entry["id"]}__t{trial}')
    ]
    total = len(entries) * args.k
    done = total - len(pending)
    print(f'Sweep {run_dir.name}: {done}/{total} already done, {len(pending)} queued')
    if not pending:
        return 0

    ctx = mp.get_context('spawn')
    job_queue: Any = ctx.Queue()
    for job in pending:
        job_queue.put(job)
    boot_lock = ctx.Lock()
    last_boot = ctx.Value('d', 0.0)

    n_workers = min(max(1, args.workers), len(pending))
    procs = [
        ctx.Process(
            target=_worker_main,
            args=(
                args.base_instance + idx,
                job_queue,
                run_dir,
                base_cfg,
                args.boot_timeout,
                args.stagger,
                args.recycle_every,
                args.infra_retries,
                bool(args.keep_saves),
                boot_lock,
                last_boot,
            ),
        )
        for idx in range(n_workers)
    ]
    for p in procs:
        p.start()
    try:
        for p in procs:
            p.join()
    except KeyboardInterrupt:
        print('\nInterrupted — stopping workers...', flush=True)
        for p in procs:
            p.terminate()
        for p in procs:
            p.join(timeout=10)
        return 130

    failed = sum(1 for p in procs if p.exitcode not in (0, None))
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
