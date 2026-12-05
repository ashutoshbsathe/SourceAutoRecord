"""Python gRPC client for the Portal 2 SAR Harness."""

import queue
import threading
from multiprocessing import resource_tracker
from multiprocessing import shared_memory

import grpc
import numpy as np

from . import harness_pb2
from . import harness_pb2_grpc

_SLOW_CMDS = frozenset({'goto', 'move', 'traverse'})

_CHANNEL_OPTIONS = [
    ('grpc.keepalive_time_ms', 60000),
    ('grpc.keepalive_timeout_ms', 150000),
    ('grpc.keepalive_permit_without_calls', 1),
    ('grpc.http2.max_pings_without_data', 0),
]


def macro_timeout(cmd: str | None) -> float:
    """Return a client timeout above the command's server-side tick budget."""
    return 120.0 if cmd in _SLOW_CMDS else 30.0


class P2Harness:
    """Python interface for controlling Portal 2 via the SAR gRPC Harness."""

    def __init__(self, address: str = 'localhost:50051'):
        """Initialize the gRPC channel and stub for the given server address."""
        self.address = address
        self.channel = grpc.insecure_channel(self.address, options=_CHANNEL_OPTIONS)
        self.stub = harness_pb2_grpc.Portal2HarnessStub(self.channel)
        self.shm = None
        self.shm_width = 0
        self.shm_height = 0

        self._action_queue = None
        self._response_queue = None
        self._stream_thread = None
        self._stop_event = None

    def handshake(
        self, client_version: str = 'P2Harness Python', client_id: str = 'p2harness'
    ) -> harness_pb2.HandshakeResponse:
        """Perform InitialHandshake and map the shared memory framebuffer."""
        req = harness_pb2.HandshakeRequest(
            client_version=client_version, client_id=client_id
        )
        resp = self.stub.InitialHandshake(req)

        self.shm_width = resp.shm_width
        self.shm_height = resp.shm_height

        if resp.shm_size > 0:
            shm_name = resp.shm_name if resp.shm_name else 'portal2_harness_framebuffer'
            try:
                if self.shm is not None:
                    self.shm.close()
                self.shm = shared_memory.SharedMemory(name=shm_name)
                resource_tracker.unregister(self.shm._name, 'shared_memory')
            except FileNotFoundError:
                print(
                    'Warning: Server reported SHM size, but failed to open '
                    f"shared memory file '{shm_name}'."
                )
                self.shm = None

        return resp

    def observe(self, copy_pixels: bool = False) -> harness_pb2.GameState:
        """Call Observe RPC to fetch the current game state."""
        return self.stub.Observe(
            harness_pb2.ObserveRequest(copy_pixels_to_shm=copy_pixels)
        )

    def raycast(
        self,
        yaw: float,
        pitch: float,
        timeout: float = 10.0,
        *,
        ignore_transparent: bool = False,
    ) -> harness_pb2.RaycastResponse:
        """Call camera-FOV-gated Raycast RPC along (yaw, pitch)."""
        return self.stub.Raycast(
            harness_pb2.RaycastRequest(
                yaw=yaw,
                pitch=pitch,
                ignore_transparent=bool(ignore_transparent),
            ),
            timeout=timeout,
        )

    def save_state(
        self, save_dir: str, tag: str, timeout: float = 30.0
    ) -> harness_pb2.SaveResponse:
        """Call SaveState RPC to write an atomic .p2sav checkpoint."""
        return self.stub.SaveState(
            harness_pb2.SaveRequest(save_dir=save_dir, tag=tag), timeout=timeout
        )

    def load_state(
        self,
        save_dir: str,
        tag: str,
        copy_pixels: bool = False,
        timeout: float = 60.0,
    ) -> harness_pb2.LoadResponse:
        """Call LoadState RPC to restore a .p2sav checkpoint."""
        return self.stub.LoadState(
            harness_pb2.LoadRequest(
                save_dir=save_dir, tag=tag, copy_pixels_to_shm=copy_pixels
            ),
            timeout=timeout,
        )

    def act(self, action: harness_pb2.ActionRequest) -> harness_pb2.ActionResponse:
        """Call Act RPC to send a synchronous action."""
        return self.stub.Act(action)

    def execute_command(
        self, command: str, timeout: float | None = None
    ) -> harness_pb2.CommandResponse:
        """Call ExecuteCommand RPC to run a server console command."""
        return self.stub.ExecuteCommand(
            harness_pb2.CommandRequest(command=command), timeout=timeout
        )

    def render_demo(
        self,
        demo_path: str,
        output_path: str = '',
        capture_pixels: bool = True,
        timeout: float | None = None,
    ) -> harness_pb2.RenderDemoResponse:
        """Call RenderDemo RPC to convert a demo file to a rollout."""
        req = harness_pb2.RenderDemoRequest(
            demo_path=demo_path,
            output_path=output_path,
            capture_pixels=capture_pixels,
        )
        return self.stub.RenderDemo(req, timeout=timeout)

    def reset(
        self,
        map_name: str = '',
        obs_mode: int = 0,
        copy_pixels: bool = False,
    ) -> harness_pb2.ResetResponse:
        """Call Reset RPC to restart the level or load a map."""
        self.stop_agent_loop()
        req = harness_pb2.ResetRequest(
            map_name=map_name,
            obs_mode=obs_mode,
            copy_pixels_to_shm=copy_pixels,
        )
        return self.stub.Reset(req)

    def _private_action_generator(self):
        """Yield queued AgentMessages for the bidirectional gRPC stream."""
        while True:
            stop = self._stop_event
            if stop is None or stop.is_set():
                break
            try:
                action_msg = self._action_queue.get(timeout=0.1)
                yield action_msg
            except queue.Empty:
                continue

    def _stream_worker(self):
        """Manage the AgentLoop bidirectional stream on a background thread."""
        try:
            responses = self.stub.AgentLoop(self._private_action_generator())
            for resp in responses:
                if self._stop_event.is_set():
                    responses.cancel()
                    break
                self._response_queue.put(resp)
        except grpc.RpcError as e:
            if e.code() != grpc.StatusCode.CANCELLED:
                print(f'AgentLoop RPC stream dropped: {e.code()} {e.details()}')
            self._response_queue.put(e)

    def start_agent_loop(self):
        """Start the background AgentLoop stream thread."""
        self.stop_agent_loop()

        self._stop_event = threading.Event()
        self._action_queue = queue.Queue(maxsize=1)
        self._response_queue = queue.Queue(maxsize=1)

        self._stream_thread = threading.Thread(target=self._stream_worker, daemon=True)
        self._stream_thread.start()

    def stop_agent_loop(self):
        """Stop the background AgentLoop stream thread if running."""
        if self._stop_event is not None:
            self._stop_event.set()
        if self._stream_thread is not None:
            self._stream_thread.join(timeout=1.0)
            self._stream_thread = None
        self._stop_event = None

    def step_agent_loop(
        self, action_msg: harness_pb2.AgentMessage, timeout: float = 5.0
    ) -> harness_pb2.EnvironmentMessage:
        """Push one AgentMessage to the stream and wait for its EnvironmentMessage."""
        if self._stream_thread is None or not self._stream_thread.is_alive():
            raise RuntimeError(
                'AgentLoop stream is not running. Call start_agent_loop() first.'
            )

        while not self._response_queue.empty():
            self._response_queue.get_nowait()

        self._action_queue.put(action_msg)

        try:
            resp = self._response_queue.get(timeout=timeout)
            if isinstance(resp, Exception):
                raise resp
            return resp
        except queue.Empty:
            raise TimeoutError('Timed out waiting for response from AgentLoop stream.')

    def step_macro(
        self,
        macro_req: harness_pb2.MacroRequest,
        copy_pixels: bool = False,
        timeout: float | None = None,
    ) -> tuple[harness_pb2.MacroResult, harness_pb2.GameState]:
        """Send one typed macro command and return (MacroResult, GameState)."""
        if timeout is None:
            timeout = macro_timeout(macro_req.WhichOneof('cmd'))
        env = self.step_agent_loop(
            harness_pb2.AgentMessage(macro=macro_req, copy_pixels_to_shm=copy_pixels),
            timeout=timeout,
        )
        return env.macro_result, env.state

    def get_shm_pixels(self) -> np.ndarray:
        """Read a copy of the RGB framebuffer from shared memory."""
        if self.shm is None or self.shm_width == 0 or self.shm_height == 0:
            raise RuntimeError(
                'Shared memory not initialized. Call handshake() first and verify '
                'the server reported a non-zero SHM size.'
            )
        frame = np.ndarray(
            (self.shm_height, self.shm_width, 3), dtype=np.uint8, buffer=self.shm.buf
        )
        return frame.copy()

    def close(self):
        """Stop the stream, detach shared memory, and close the gRPC channel."""
        self.stop_agent_loop()
        if self.shm is not None:
            self.shm.close()
            self.shm = None
        if self.channel is not None:
            self.channel.close()
            self.channel = None

    def __del__(self):
        """Release stream, shared memory, and channel resources."""
        self.close()
