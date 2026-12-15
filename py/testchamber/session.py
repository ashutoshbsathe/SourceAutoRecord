"""Shared Portal 2 instance lifecycle, handshake polling, and demo capture."""

import os
import shutil
import subprocess
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import grpc
from game_launcher import DEFAULT_GAME_ARGS
from game_launcher import DEFAULT_GAMESCOPE_ARGS
from game_launcher import STEAM_ROOT
from game_launcher import GameInstance
from game_launcher import get_instance_specific_args
from p2harness import P2Harness

from .world import PhysicsConstants


def git_sha() -> str:
    """Return the short HEAD git SHA, or empty string if unavailable."""
    try:
        out = subprocess.check_output(
            ['git', 'rev-parse', '--short', 'HEAD'],
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=2.0,
        )
        return out.strip()
    except Exception:
        return ''


def portal2_game_dir() -> Path:
    """Resolve the local Portal 2 game directory from STEAM_ROOT."""
    return Path(os.path.expanduser(STEAM_ROOT)) / 'steamapps/common/Portal 2/portal2'


def wait_for_handshake(
    harness: P2Harness, instance: GameInstance | None, timeout: float
) -> Any:
    """Poll InitialHandshake until the server responds, the game dies, or timeout."""
    deadline = time.monotonic() + timeout
    attempt = 0
    while True:
        try:
            return harness.handshake()
        except grpc.RpcError as exc:
            if instance is not None and not instance.is_alive():
                raise RuntimeError(
                    f'game process died during boot; see {instance.log_file_path}'
                ) from exc
            if time.monotonic() >= deadline:
                raise RuntimeError(
                    f'gRPC server not reachable after {timeout:.0f}s'
                ) from exc
            attempt += 1
            print(f'  waiting for harness... (attempt {attempt})')
            time.sleep(min(3.0, 1.0 + 0.5 * attempt))


def boot_instance(
    instance_id: int,
    *,
    boot_timeout: float = 180.0,
    log_file_path: str | None = None,
    stagger_s: float = 0.0,
    boot_lock: Any = None,
    last_boot: Any = None,
) -> tuple[GameInstance, P2Harness, PhysicsConstants]:
    """Launch one Portal 2 gamescope instance and complete its gRPC handshake."""
    if log_file_path is not None:
        Path(log_file_path).parent.mkdir(parents=True, exist_ok=True)
    instance = GameInstance(
        instance_id=instance_id,
        gamescope_args=DEFAULT_GAMESCOPE_ARGS.copy(),
        game_args=DEFAULT_GAME_ARGS.copy() + get_instance_specific_args(instance_id),
        log_file_path=log_file_path,
    )
    if boot_lock is not None and last_boot is not None:
        with boot_lock:
            wait_s = stagger_s - (time.monotonic() - last_boot.value)
            if last_boot.value > 0 and wait_s > 0:
                time.sleep(wait_s)
            instance.start()
            last_boot.value = time.monotonic()
    else:
        instance.start()

    harness = P2Harness(address=f'localhost:{50000 + instance_id}')
    try:
        hs = wait_for_handshake(harness, instance, boot_timeout)
        pb_phys = hs.physics if hs.HasField('physics') else None
        return instance, harness, PhysicsConstants.from_proto(pb_phys)
    except Exception:
        harness.close()
        instance.stop()
        raise


def teardown_instance(instance: GameInstance | None, harness: P2Harness | None) -> None:
    """Close gRPC client and stop Portal 2 subprocess if active."""
    if harness is not None:
        harness.close()
    if instance is not None:
        instance.stop()


@contextmanager
def open_harness_session(
    *,
    instance_id: int = 0,
    address: str = '',
    attach: bool = False,
    timeout: float = 180.0,
    log_file_path: str | None = None,
) -> Iterator[tuple[P2Harness, PhysicsConstants, Any]]:
    """Launch or attach to Portal 2, yielding (harness, physics, handshake)."""
    should_launch = not attach and not address
    target = address or f'localhost:{50000 + instance_id}'
    instance: GameInstance | None = None
    harness: P2Harness | None = None
    try:
        if should_launch:
            print(f'Launching Portal 2 instance {instance_id} ...')
            instance = GameInstance(
                instance_id=instance_id,
                gamescope_args=DEFAULT_GAMESCOPE_ARGS.copy(),
                game_args=DEFAULT_GAME_ARGS.copy()
                + get_instance_specific_args(instance_id),
                log_file_path=log_file_path,
            )
            instance.start()
        print(f'Connecting to {target} ...')
        harness = P2Harness(address=target)
        hs = wait_for_handshake(harness, instance, timeout)
        pb_phys = hs.physics if hs.HasField('physics') else None
        yield harness, PhysicsConstants.from_proto(pb_phys), hs
    finally:
        if instance is not None:
            print('Tearing down game instance ...')
        teardown_instance(instance, harness)


def collect_demos(prefix: str, dest_dir: Path) -> list[str]:
    """Move recorded <prefix>*.dem files from portal2/ into dest_dir."""
    game_dir = portal2_game_dir()
    if not game_dir.is_dir():
        return []
    moved: list[str] = []
    for src in sorted(game_dir.glob(f'{prefix}*.dem')):
        dest_dir.mkdir(parents=True, exist_ok=True)
        dst = dest_dir / src.name.replace(prefix, 'demo', 1)
        shutil.move(str(src), str(dst))
        moved.append(dst.name)
    return moved


@contextmanager
def demo_recording(
    harness: P2Harness,
    dest_dir: Path,
    *,
    enabled: bool,
    instance_id: int = 0,
) -> Iterator[None]:
    """Record native Portal 2 .dem files for an episode and move them to dest_dir."""
    if not enabled:
        yield
        return
    prefix = f'_p2h_demo_{instance_id}_{os.getpid()}'
    harness.execute_command(f'sar_record_prefix ""; record {prefix}', timeout=10.0)
    try:
        yield
    finally:
        try:
            harness.execute_command('stop', timeout=10.0)
        except Exception:
            pass
        collect_demos(prefix, dest_dir)
