"""Process launcher for isolated Portal 2 + gamescope SAR harness instances."""

import logging
import os
import signal
import subprocess
import time

from dotenv import load_dotenv

# Steam paths. The game library may live on a secondary drive -- set STEAM_ROOT
# in .env (see .env.example), mirroring install.sh. The Steam *runtime* stays in
# the standard client install (~/.steam/root). Order: real env > .env > default.
_ENV_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), '.env'
)
load_dotenv(_ENV_PATH)
STEAM_ROOT = os.environ.get('STEAM_ROOT', '~/.steam/root')


def _resolve_steam_runtime_sh() -> str:
    """Resolve a working 32-bit Steam runtime runner."""
    override = os.environ.get('STEAM_RUNTIME_SH')
    if override:
        return override
    for candidate in (
        f'{STEAM_ROOT}/steamapps/common/LegacySteamRuntime/run.sh',
        '~/.steam/root/steamapps/common/LegacySteamRuntime/run.sh',
        f'{STEAM_ROOT}/steamapps/common/SteamLinuxRuntime/steam-runtime/run.sh',
        '~/.steam/root/steamapps/common/SteamLinuxRuntime/steam-runtime/run.sh',
        '~/.steam/root/ubuntu12_32/steam-runtime/run.sh',
    ):
        if os.path.isfile(os.path.expanduser(candidate)):
            return candidate
    return '~/.steam/root/ubuntu12_32/steam-runtime/run.sh'


DEFAULT_STEAM_RUNTIME_SH = _resolve_steam_runtime_sh()
DEFAULT_PORTAL2_SH = f'{STEAM_ROOT}/steamapps/common/Portal 2/portal2.sh'

DEFAULT_GAMESCOPE_ARGS = [
    '-w',
    '640',
    '-h',
    '480',
    '-W',
    '640',
    '-H',
    '480',
    '-b',
]

DEFAULT_GAME_ARGS = [
    '-game',
    'portal2',
    '-nosteam',
    '-novid',
    '-vulkan',
    '-windowed',
    '-low',
    '-nomousegrab',
    '+engine_no_focus_sleep 0',
]

ENABLE_HARNESS_CMD = ['+sar_harness', '1']


def get_instance_specific_args(instance_id: int) -> list[str]:
    """Return non-overlapping ports and harness flags for instance N."""
    return [
        '+tv_port',
        str(47000 + instance_id),
        '+hostport',
        str(48000 + instance_id),
        '+clientport',
        str(49000 + instance_id),
        '+sar_harness_instance',
        str(instance_id),
    ] + ENABLE_HARNESS_CMD


# Seconds to wait after the *last* instance launches before returning from start_all().
DEFAULT_BOOT_WAIT_TIME = 10
# Seconds between consecutive instance launches (avoids VPK file-lock contention).
DEFAULT_STAGGER_DELAY = 2 * DEFAULT_BOOT_WAIT_TIME

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


class GameInstance:
    """Wrapper around a single Portal 2 + gamescope subprocess."""

    def __init__(
        self,
        instance_id: int,
        gamescope_args: list[str],
        game_args: list[str],
        steam_runtime_sh: str = DEFAULT_STEAM_RUNTIME_SH,
        portal2_sh: str = DEFAULT_PORTAL2_SH,
        debug: bool = False,
        log_file_path: str | None = None,
    ):
        """Configure paths, args, and log target for one game instance."""
        self.instance_id = instance_id
        self.gamescope_args = gamescope_args
        self.game_args = game_args
        self.steam_runtime_sh = steam_runtime_sh
        self.portal2_sh = portal2_sh
        self.debug = debug
        self.process: subprocess.Popen | None = None
        self.log_file_path = log_file_path or f'portal2_instance_{self.instance_id}.log'

    def start(self):
        """Build the command and spawn the subprocess."""
        if self.process is not None and self.is_alive():
            logger.warning(f'[Instance {self.instance_id}] Already running.')
            return

        steam_runtime_sh = os.path.expanduser(self.steam_runtime_sh)
        portal2_sh = os.path.expanduser(self.portal2_sh)

        command = (
            (
                ['gamescope']
                + self.gamescope_args
                + ['--', steam_runtime_sh, portal2_sh]
                + self.game_args
            )
            if self.gamescope_args
            else [steam_runtime_sh, portal2_sh] + self.game_args
        )
        if self.debug:
            strace_log = f'strace_instance_{self.instance_id}.log'
            command = [
                'strace',
                '-f',  # follow forks (run.sh → portal2_linux)
                '-tt',  # microsecond timestamps
                '-o',
                strace_log,  # write to file (keeps game stdout clean)
                '-s',
                '256',  # longer string captures
                '--',
                *command,
            ]

        logger.info(f'[Instance {self.instance_id}] Starting: {" ".join(command)}')
        self.log_file = open(self.log_file_path, 'w')
        self.process = subprocess.Popen(
            command,
            stdout=self.log_file,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        logger.info(f'[Instance {self.instance_id}] PID: {self.process.pid}')

    def stop(self):
        """Gracefully terminate (SIGTERM → SIGKILL fallback)."""
        if self.process is None:
            return
        logger.info(f'[Instance {self.instance_id}] Stopping...')
        try:
            os.killpg(os.getpgid(self.process.pid), signal.SIGTERM)
            self.process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            logger.warning(
                f'[Instance {self.instance_id}] SIGTERM timed out, sending SIGKILL.'
            )
            os.killpg(os.getpgid(self.process.pid), signal.SIGKILL)
            self.process.wait()
        except Exception as e:
            logger.error(f'[Instance {self.instance_id}] Error stopping: {e}')
        finally:
            self.process = None
            if hasattr(self, 'log_file') and not self.log_file.closed:
                self.log_file.close()
        logger.info(f'[Instance {self.instance_id}] Stopped.')

    def restart(self):
        """Stop and restart the process."""
        logger.info(f'[Instance {self.instance_id}] Restarting...')
        self.stop()
        time.sleep(2)  # brief pause so OS releases port / SHM
        self.start()

    def is_alive(self) -> bool:
        """Return True if the Portal 2 subprocess is still running."""
        if self.process is None:
            return False
        retcode = self.process.poll()
        if retcode is not None:
            logger.error(f'[Instance {self.instance_id}] Died with code {retcode}.')
            self.process = None
            return False
        return True
