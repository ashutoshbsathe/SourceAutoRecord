"""Local playtest launcher and feedback curation UI for Portal 2 Workshop maps.

Usage:
    PYTHONPATH=py uv run python -m bsp_recon.playtest
"""

import argparse
import collections
import datetime
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any

from game_launcher import DEFAULT_PORTAL2_SH
from game_launcher import DEFAULT_STEAM_RUNTIME_SH
from game_launcher import STEAM_ROOT

from .sieve import classify_bucket
from .workshop import read_steam_ugc_history

BUCKETS = ('Easy', 'No-Elements', 'Medium', 'Hard-Tricky', 'Hard-Large')
DEFAULT_RECON = Path('artifacts/workshop/recon.jsonl')
DEFAULT_LOCAL_RECON = Path('artifacts/workshop/local_recon.jsonl')
DEFAULT_CATALOG = Path('artifacts/workshop/catalog.jsonl')
DEFAULT_UPVOTED = Path('artifacts/workshop/upvoted_ids.txt')
DEFAULT_REVIEWS = Path('artifacts/workshop/playtest_reviews.json')
DEFAULT_SUITE = Path('artifacts/workshop/suite_v1.json')
_ASSETS_DIR = Path(__file__).resolve().parent / 'assets'
_WORKSHOP_URL = 'https://steamcommunity.com/sharedfiles/filedetails/?id='
_URL_ID_RE = re.compile(r'[?&]id=(\d+)')
_BARE_ID_RE = re.compile(r'^\s*(\d+)\s*$')


def default_steam_root() -> Path:
    """Return expanded STEAM_ROOT path."""
    return Path(os.path.expanduser(STEAM_ROOT))


def default_game_dir() -> Path:
    """Return the active Portal 2 game directory (<STEAM_ROOT>/.../portal2)."""
    return default_steam_root() / 'steamapps/common/Portal 2/portal2'


def load_upvoted_ids(path: Path | None) -> set[str]:
    """Extract Workshop IDs from an optional file of IDs or Workshop URLs."""
    if path is None or not path.is_file():
        return set()
    ids: set[str] = set()
    for line in path.read_text(encoding='utf-8', errors='ignore').splitlines():
        ids.update(_URL_ID_RE.findall(line))
        m = _BARE_ID_RE.match(line)
        if m:
            ids.add(m.group(1))
    return ids


def _load_catalog_handles(catalog_path: Path | None) -> dict[str, str]:
    if catalog_path is None or not catalog_path.is_file():
        return {}
    out: dict[str, str] = {}
    for line in catalog_path.read_text(encoding='utf-8').splitlines():
        if not line.strip():
            continue
        it = json.loads(line)
        pid = str(it.get('publishedfileid', ''))
        hc = str(it.get('hcontent_file', ''))
        if pid and hc:
            out[pid] = hc
    return out


def _write_json_atomic(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + '.tmp')
    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + '\n', 'utf-8')
    os.replace(tmp, path)


def _iter_recon_records(
    recon_path: Path, local_recon_path: Path | None
) -> list[dict[str, Any]]:
    by_id: dict[str, dict[str, Any]] = {}
    for path in (recon_path, local_recon_path):
        if path is None or not path.is_file():
            continue
        for line in path.read_text(encoding='utf-8').splitlines():
            if not line.strip():
                continue
            rec = json.loads(line)
            mid = str(rec.get('id', ''))
            if mid:
                by_id[mid] = rec
    return list(by_id.values())


def load_candidates(
    recon_path: Path,
    *,
    local_recon_path: Path | None = None,
    catalog_path: Path | None = None,
    steam_root: Path | None = None,
    upvoted_path: Path | None = None,
    shortlist_per_bucket: int = 8,
) -> list[dict[str, Any]]:
    """Load clean PeTI candidates prioritized by upvoted and played Steam history."""
    subscribed, consumed = (
        read_steam_ugc_history(steam_root) if steam_root is not None else ({}, set())
    )
    upvoted = load_upvoted_ids(upvoted_path)
    cat_handles = _load_catalog_handles(catalog_path)

    by_bucket: dict[str, list[dict[str, Any]]] = collections.defaultdict(list)
    for rec in _iter_recon_records(recon_path, local_recon_path):
        if not rec.get('clean_peti'):
            continue
        bucket = classify_bucket(rec)
        if bucket not in BUCKETS:
            continue
        ws = rec.get('workshop') or {}
        elems = {k: v for k, v in (rec.get('elements') or {}).items() if v > 0}
        mid = str(rec['id'])
        hc = str(rec.get('hcontent_file') or cat_handles.get(mid, ''))
        is_sub = mid in subscribed
        is_played = is_sub or (bool(hc) and hc in consumed)
        by_bucket[bucket].append(
            {
                'id': mid,
                'title': ws.get('title') or mid,
                'bucket': bucket,
                'shortlist': False,
                'played': is_played,
                'subscribed': is_sub,
                'upvoted': mid in upvoted,
                'time_subscribed': subscribed.get(mid, 0),
                'map_cmd': rec.get('map_cmd') or f'workshop/sieve/{mid}',
                'workshop_url': f'{_WORKSHOP_URL}{mid}',
                'score': round(float(ws.get('score', 0.0)), 4),
                'votes_up': int(ws.get('votes_up', 0)),
                'subscriptions': int(ws.get('subscriptions', 0)),
                'style': rec.get('style', 'unknown'),
                'entity_count': int(rec.get('entity_count', 0)),
                'delta_z': round(float(rec.get('delta_z', 0.0)), 1),
                'span_xy': round(float(rec.get('span_xy', 0.0)), 1),
                'elements': elems,
                'elements_text': ', '.join(f'{k}:{v}' for k, v in elems.items())
                or 'none',
            }
        )

    candidates: list[dict[str, Any]] = []
    for bucket in BUCKETS:
        items = by_bucket[bucket]
        items.sort(
            key=lambda r: (
                r['upvoted'],
                r['played'],
                r['score'],
                r['votes_up'],
            ),
            reverse=True,
        )
        for idx, item in enumerate(items):
            item['shortlist'] = idx < shortlist_per_bucket
        candidates.extend(items)
    candidates.sort(
        key=lambda r: (
            r['upvoted'],
            r['played'],
            -BUCKETS.index(r['bucket']),
            r['score'],
            r['votes_up'],
        ),
        reverse=True,
    )
    return candidates


def load_reviews(path: Path) -> dict[str, dict[str, Any]]:
    """Load persisted playtest reviews keyed by map ID."""
    if not path.is_file():
        return {}
    raw = json.loads(path.read_text(encoding='utf-8'))
    return raw if isinstance(raw, dict) else {}


def build_launch_cmd(
    map_cmd: str,
    map_id: str,
    *,
    record_demo: bool = True,
    stamp: str | None = None,
    steam_runtime_sh: str = DEFAULT_STEAM_RUNTIME_SH,
    portal2_sh: str = DEFAULT_PORTAL2_SH,
) -> tuple[list[str], str | None]:
    """Build Portal 2 argv for interactive human playtesting."""
    cmd = [
        os.path.expanduser(steam_runtime_sh),
        os.path.expanduser(portal2_sh),
        '-game',
        'portal2',
        '-nosteam',
        '-novid',
        '-vulkan',
        '+plugin_load',
        'sar',
        '+r_drawparticles',
        '1',
        '+sv_player_collide_with_laser',
        '1',
        '+sar_harness',
        '0',
        '+sar_harness_annotate',
        '0',
        '+sar_harness_goto_debug',
        '0',
        '+sv_cheats',
        '0',
    ]
    demo_stem: str | None = None
    if record_demo:
        ts = stamp or datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
        demo_stem = f'{map_id}_{ts}'
        cmd.extend(
            [
                '+sar_record_mkdir',
                '1',
                '+sar_record_prefix',
                'playtest_demos/',
                '+sar_record_at',
                '0',
                '+sar_record_at_demo_name',
                demo_stem,
                '+sar_record_at_increment',
                '1',
                '+sar_autorecord',
                '1',
            ]
        )
    else:
        cmd.extend(['+sar_record_at', '-1', '+sar_autorecord', '0'])
    cmd.extend(['+map', map_cmd])
    return cmd, demo_stem


def export_suite(
    candidates: list[dict[str, Any]],
    reviews: dict[str, dict[str, Any]],
    out_path: Path,
) -> dict[str, Any]:
    """Export all included maps to a testchamber.batch-compatible suite JSON."""
    by_id = {c['id']: c for c in candidates}
    tier_rank = {b: i for i, b in enumerate(BUCKETS)}
    entries: list[dict[str, Any]] = []
    for mid, rev in reviews.items():
        if rev.get('verdict') != 'include' or mid not in by_id:
            continue
        cand = by_id[mid]
        tier = rev.get('tier') or cand['bucket']
        entries.append(
            {
                'id': mid,
                'map': cand['map_cmd'],
                'title': cand['title'],
                'tier': tier,
                'workshop_url': cand['workshop_url'],
                'rating': rev.get('rating'),
                'solved': bool(rev.get('solved')),
                'tags': rev.get('tags', []),
                'notes': rev.get('notes', ''),
            }
        )
    entries.sort(key=lambda e: (tier_rank.get(e['tier'], 99), e['title'].lower()))
    payload = {
        'generated_at': datetime.datetime.now().isoformat(timespec='seconds'),
        'maps': entries,
    }
    _write_json_atomic(out_path, payload)
    return payload


class PlaytestState:
    """Thread-safe controller for Portal 2 launches, session timing, and reviews."""

    def __init__(
        self,
        candidates: list[dict[str, Any]],
        reviews_path: Path,
        suite_path: Path,
        game_dir: Path,
    ) -> None:
        """Initialize playtest state from candidates and persisted reviews."""
        self.candidates = candidates
        self.by_id = {c['id']: c for c in candidates}
        self.reviews_path = reviews_path
        self.suite_path = suite_path
        self.game_dir = game_dir
        self.reviews = load_reviews(reviews_path)
        self.lock = threading.Lock()
        self._proc: subprocess.Popen[bytes] | None = None
        self._log_fh: Any = None
        self._active: dict[str, Any] | None = None
        self._last_finished: dict[str, Any] | None = None
        self._finish_seq = 0

    def _collect_demos(self, demo_stem: str | None) -> list[dict[str, Any]]:
        if not demo_stem:
            return []
        demo_dir = self.game_dir / 'playtest_demos'
        if not demo_dir.is_dir():
            return []
        out = []
        for p in sorted(demo_dir.glob(f'{demo_stem}*.dem')):
            out.append({'name': p.name, 'bytes': p.stat().st_size})
        return out

    def _finalize_if_exited_locked(self) -> None:
        if self._proc is None or self._active is None:
            return
        code = self._proc.poll()
        if code is None:
            return
        duration_s = round(time.monotonic() - self._active['t0'], 1)
        mid = self._active['map_id']
        demos = self._collect_demos(self._active['demo_stem'])
        session = {
            'started_at': self._active['started_at'],
            'duration_s': duration_s,
            'exit_code': code,
            'demos': demos,
        }
        rev = dict(self.reviews.get(mid, {}))
        rev.setdefault('play_sessions', []).append(session)
        self.reviews[mid] = rev
        _write_json_atomic(self.reviews_path, self.reviews)

        self._finish_seq += 1
        self._last_finished = {
            'seq': self._finish_seq,
            'map_id': mid,
            'session': session,
            'review': rev,
        }
        if self._log_fh is not None:
            self._log_fh.close()
            self._log_fh = None
        self._proc = None
        self._active = None

    def status(self) -> dict[str, Any]:
        """Return live Portal 2 status and latest completed session."""
        with self.lock:
            self._finalize_if_exited_locked()
            running = None
            if self._active is not None:
                running = {
                    'map_id': self._active['map_id'],
                    'title': self._active['title'],
                    'elapsed_s': round(time.monotonic() - self._active['t0'], 1),
                    'record_demo': self._active['demo_stem'] is not None,
                    'pid': self._proc.pid if self._proc is not None else None,
                }
            return {'running': running, 'last_finished': self._last_finished}

    def launch(self, map_id: str, *, record_demo: bool = True) -> dict[str, Any]:
        """Spawn Portal 2 directly into the requested sieve map."""
        with self.lock:
            self._finalize_if_exited_locked()
            if self._proc is not None:
                raise RuntimeError(
                    f'Portal 2 already running ({self._active["title"]})'
                )
            cand = self.by_id.get(map_id)
            if cand is None:
                raise KeyError(f'Unknown map_id: {map_id}')
            bsp_file = self.game_dir / 'maps' / f'{cand["map_cmd"]}.bsp'
            if not bsp_file.is_file():
                raise FileNotFoundError(
                    f'Map BSP not found at {bsp_file} (check workshop/sieve symlink)'
                )
            cmd, demo_stem = build_launch_cmd(
                cand['map_cmd'], map_id, record_demo=record_demo
            )
            log_path = self.reviews_path.parent / 'playtest_portal2.log'
            log_path.parent.mkdir(parents=True, exist_ok=True)
            self._log_fh = log_path.open('wb')
            self._proc = subprocess.Popen(
                cmd,
                stdout=self._log_fh,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
            self._active = {
                'map_id': map_id,
                'title': cand['title'],
                't0': time.monotonic(),
                'started_at': datetime.datetime.now().isoformat(timespec='seconds'),
                'demo_stem': demo_stem,
            }
            return {
                'ok': True,
                'pid': self._proc.pid,
                'map_id': map_id,
                'demo_stem': demo_stem,
            }

    def stop(self) -> dict[str, Any]:
        """Terminate the running Portal 2 process group and log its session."""
        with self.lock:
            self._finalize_if_exited_locked()
            if self._proc is None:
                return {'ok': True, 'stopped': False}
            try:
                pgid = os.getpgid(self._proc.pid)
                os.killpg(pgid, signal.SIGTERM)
                self._proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                os.killpg(os.getpgid(self._proc.pid), signal.SIGKILL)
                self._proc.wait(timeout=5)
            except ProcessLookupError:
                pass
            self._finalize_if_exited_locked()
            return {'ok': True, 'stopped': True, 'last_finished': self._last_finished}

    def save_review(self, map_id: str, data: dict[str, Any]) -> dict[str, Any]:
        """Update and persist feedback fields for a map without dropping sessions."""
        with self.lock:
            if map_id not in self.by_id:
                raise KeyError(f'Unknown map_id: {map_id}')
            existing = dict(self.reviews.get(map_id, {}))
            verdict = data.get('verdict') or ''
            if verdict not in ('', 'include', 'maybe', 'reject'):
                raise ValueError(f'Invalid verdict: {verdict}')
            existing.update(
                {
                    'verdict': verdict,
                    'tier': data.get('tier') or self.by_id[map_id]['bucket'],
                    'solved': bool(data.get('solved', False)),
                    'rating': data.get('rating'),
                    'tags': [str(t) for t in data.get('tags', []) if str(t).strip()],
                    'notes': str(data.get('notes', '')),
                    'updated_at': datetime.datetime.now().isoformat(timespec='seconds'),
                }
            )
            self.reviews[map_id] = existing
            _write_json_atomic(self.reviews_path, self.reviews)
            return existing

    def export(self) -> dict[str, Any]:
        """Write current included maps to suite_path."""
        with self.lock:
            payload = export_suite(self.candidates, self.reviews, self.suite_path)
            return {'path': str(self.suite_path), 'count': len(payload['maps'])}


def make_handler(state: PlaytestState) -> type[BaseHTTPRequestHandler]:
    """Bind a PlaytestState instance to a minimal HTTP JSON/HTML request handler."""
    html_bytes = (_ASSETS_DIR / 'playtest.html').read_bytes()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _send(self, code: int, body: bytes, content_type: str) -> None:
            self.send_response(code)
            self.send_header('Content-Type', content_type)
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            self.wfile.write(body)

        def _send_json(self, code: int, payload: Any) -> None:
            self._send(
                code,
                json.dumps(payload, ensure_ascii=False).encode('utf-8'),
                'application/json; charset=utf-8',
            )

        def _read_json(self) -> dict[str, Any]:
            length = int(self.headers.get('Content-Length', '0'))
            raw = self.rfile.read(length) if length > 0 else b'{}'
            return json.loads(raw.decode('utf-8'))

        def do_GET(self) -> None:  # noqa: N802
            if self.path in ('/', '/index.html'):
                self._send(HTTPStatus.OK, html_bytes, 'text/html; charset=utf-8')
            elif self.path == '/api/maps':
                with state.lock:
                    payload = {
                        'maps': state.candidates,
                        'reviews': state.reviews,
                        'suite_path': str(state.suite_path),
                    }
                self._send_json(HTTPStatus.OK, payload)
            elif self.path == '/api/status':
                self._send_json(HTTPStatus.OK, state.status())
            else:
                self._send_json(HTTPStatus.NOT_FOUND, {'error': 'not found'})

        def do_POST(self) -> None:  # noqa: N802
            try:
                body = self._read_json()
                if self.path == '/api/launch':
                    res = state.launch(
                        str(body['map_id']),
                        record_demo=bool(body.get('record_demo', True)),
                    )
                elif self.path == '/api/stop':
                    res = state.stop()
                elif self.path == '/api/review':
                    rev = state.save_review(str(body['map_id']), body)
                    res = {'ok': True, 'review': rev}
                elif self.path == '/api/export':
                    res = state.export()
                else:
                    self._send_json(HTTPStatus.NOT_FOUND, {'error': 'not found'})
                    return
                self._send_json(HTTPStatus.OK, res)
            except (KeyError, ValueError, FileNotFoundError, RuntimeError) as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {'error': str(exc)})

    return Handler


def build_parser() -> argparse.ArgumentParser:
    """Build CLI parser for the playtest curation web server."""
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--recon', type=Path, default=DEFAULT_RECON)
    ap.add_argument('--local-recon', type=Path, default=DEFAULT_LOCAL_RECON)
    ap.add_argument('--catalog', type=Path, default=DEFAULT_CATALOG)
    ap.add_argument('--upvoted', type=Path, default=DEFAULT_UPVOTED)
    ap.add_argument('--steam-root', type=Path, default=default_steam_root())
    ap.add_argument('--reviews', type=Path, default=DEFAULT_REVIEWS)
    ap.add_argument('--suite', type=Path, default=DEFAULT_SUITE)
    ap.add_argument('--game-dir', type=Path, default=default_game_dir())
    ap.add_argument('--shortlist', type=int, default=8)
    ap.add_argument('--host', default='127.0.0.1')
    ap.add_argument('--port', type=int, default=8765)
    ap.add_argument('--no-open', action='store_true')
    return ap


def main(argv: list[str] | None = None) -> int:
    """Start the local playtest curation UI server."""
    args = build_parser().parse_args(argv)
    if not args.recon.is_file() and not args.local_recon.is_file():
        print(f'error: recon file not found: {args.recon}', file=sys.stderr)
        return 1
    candidates = load_candidates(
        args.recon,
        local_recon_path=args.local_recon,
        catalog_path=args.catalog,
        steam_root=args.steam_root,
        upvoted_path=args.upvoted,
        shortlist_per_bucket=args.shortlist,
    )
    played_n = sum(1 for c in candidates if c['played'])
    upvoted_n = sum(1 for c in candidates if c['upvoted'])
    state = PlaytestState(candidates, args.reviews, args.suite, args.game_dir)
    server = ThreadingHTTPServer((args.host, args.port), make_handler(state))
    url = f'http://{args.host}:{args.port}/'
    print(
        f'TestChamber Playtester ({len(candidates)} maps, '
        f'{played_n} played, {upvoted_n} upvoted) -> {url}',
        flush=True,
    )
    if not args.no_open:
        threading.Timer(0.25, webbrowser.open, args=(url,)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print('\nShutting down.', flush=True)
    finally:
        server.server_close()
    return 0


if __name__ == '__main__':
    sys.exit(main())
