"""Paginate Portal 2 Steam Workshop metadata and resumably download raw .bsp maps.

Usage:
    # 1. Fetch top 1,000 Singleplayer map metadata (~10 API calls, ~5s)
    uv run python py/bsp_recon/workshop.py fetch --limit 1000 \
        --out artifacts/workshop/catalog.jsonl

    # 2. Resumably download .bsp files (<= 50 MB)
    uv run python py/bsp_recon/workshop.py download artifacts/workshop/catalog.jsonl \
        --out-dir artifacts/workshop/bsps --max-mb 50 --jobs 8
"""

import argparse
import io
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import as_completed
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

_REPO = Path(__file__).resolve().parents[2]
_QUERY_URL = 'https://api.steampowered.com/IPublishedFileService/QueryFiles/v1/'
_DETAILS_URL = 'https://api.steampowered.com/IPublishedFileService/GetDetails/v1/'
_SORT_TYPES = {
    'vote': 0,
    'recent': 1,
    'subs': 9,
}


def _load_api_key() -> str:
    load_dotenv(_REPO / '.env')
    key = os.environ.get('STEAM_API_KEY', '').strip()
    if not key:
        sys.exit('STEAM_API_KEY missing (set it in .env or environment)')
    return key


def normalize_item(raw: dict[str, Any]) -> dict[str, Any]:
    """Extract compact benchmark-relevant fields from a Steam Workshop item."""
    vd = raw.get('vote_data') or {}
    return {
        'publishedfileid': str(raw.get('publishedfileid', '')),
        'title': str(raw.get('title', '')),
        'creator': str(raw.get('creator', '')),
        'time_created': int(raw.get('time_created') or 0),
        'time_updated': int(raw.get('time_updated') or 0),
        'file_size': int(raw.get('file_size') or 0),
        'filename': str(raw.get('filename', '')),
        'file_url': str(raw.get('file_url', '')),
        'hcontent_file': str(raw.get('hcontent_file', '')),
        'votes_up': int(vd.get('votes_up') or 0),
        'votes_down': int(vd.get('votes_down') or 0),
        'score': float(vd.get('score') or 0.0),
        'subscriptions': int(raw.get('subscriptions') or 0),
        'lifetime_subscriptions': int(raw.get('lifetime_subscriptions') or 0),
        'favorited': int(raw.get('favorited') or 0),
        'views': int(raw.get('views') or 0),
        'lifetime_playtime': int(raw.get('lifetime_playtime') or 0),
        'lifetime_playtime_sessions': int(raw.get('lifetime_playtime_sessions') or 0),
        'tags': [
            str(t.get('tag', '')) for t in (raw.get('tags') or []) if t.get('tag')
        ],
        'short_description': str(raw.get('short_description', '')),
    }


def _http_get_json(url: str, *, retries: int = 3) -> dict[str, Any]:
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(url, timeout=20) as resp:
                return json.loads(resp.read().decode('utf-8'))
        except (urllib.error.URLError, TimeoutError) as exc:
            if attempt + 1 >= retries:
                raise
            wait_s = 1.5 * (attempt + 1)
            print(
                f'  retry {attempt + 1}/{retries} after {exc} ({wait_s:.1f}s)',
                flush=True,
            )
            time.sleep(wait_s)
    raise RuntimeError('unreachable')


def fetch_catalog(
    out_path: Path,
    *,
    limit: int = 1000,
    sort: str = 'vote',
    delay_s: float = 0.35,
    api_key: str | None = None,
) -> int:
    """Cursor-paginate Portal 2 Singleplayer Workshop metadata into a JSONL file."""
    key = api_key or _load_api_key()
    query_type = _SORT_TYPES[sort]
    out_path.parent.mkdir(parents=True, exist_ok=True)

    seen: set[str] = set()
    cursor = '*'
    written = 0
    with out_path.open('w', encoding='utf-8') as fh:
        while written < limit:
            per_page = min(100, limit - written)
            params = urllib.parse.urlencode(
                {
                    'key': key,
                    'query_type': query_type,
                    'appid': 620,
                    'creator_appid': 620,
                    'filetype': 0,
                    'numperpage': per_page,
                    'cursor': cursor,
                    'requiredtags[0]': 'Singleplayer',
                    'excludedtags[0]': 'Cooperative',
                    'return_vote_data': 'true',
                    'return_tags': 'true',
                    'return_metadata': 'true',
                    'return_short_description': 'true',
                    'return_details': 'true',
                }
            )
            payload = _http_get_json(f'{_QUERY_URL}?{params}').get('response', {})
            items = payload.get('publishedfiledetails') or []
            if not items:
                break
            for raw in items:
                item = normalize_item(raw)
                pid = item['publishedfileid']
                if not pid or pid in seen:
                    continue
                seen.add(pid)
                fh.write(json.dumps(item, ensure_ascii=False) + '\n')
                written += 1
                if written >= limit:
                    break
            fh.flush()
            next_cursor = payload.get('next_cursor')
            if not next_cursor or next_cursor == cursor:
                break
            cursor = next_cursor
            print(f'  fetched {written}/{limit} items...', file=sys.stderr, flush=True)
            if delay_s > 0:
                time.sleep(delay_s)

    print(f'Wrote {written} items to {out_path}')
    return written


def fetch_details(
    file_ids: list[str], *, api_key: str | None = None
) -> list[dict[str, Any]]:
    """Fetch normalized Steam Workshop metadata for explicit publishedfileids."""
    key = api_key or _load_api_key()
    unique_ids = list(dict.fromkeys(str(i).strip() for i in file_ids if str(i).strip()))
    items: list[dict[str, Any]] = []
    for start in range(0, len(unique_ids), 100):
        chunk = unique_ids[start : start + 100]
        params: list[tuple[str, Any]] = [
            ('key', key),
            ('includevotes', 'true'),
            ('includetags', 'true'),
            ('includemetadata', 'true'),
            ('short_description', 'true'),
        ]
        params.extend((f'publishedfileids[{i}]', pid) for i, pid in enumerate(chunk))
        url = f'{_DETAILS_URL}?{urllib.parse.urlencode(params)}'
        raw_items = _http_get_json(url).get('response', {}).get('publishedfiledetails')
        for raw in raw_items or []:
            if raw.get('result', 1) == 1 and raw.get('publishedfileid'):
                items.append(normalize_item(raw))
    return items


def read_steam_ugc_history(steam_root: Path) -> tuple[dict[str, int], set[str]]:
    """Read local Portal 2 Workshop subscriptions and played UGC handles from Steam."""
    subscribed: dict[str, int] = {}
    consumed: set[str] = set()
    userdata = steam_root / 'userdata'
    if not userdata.is_dir():
        return subscribed, consumed

    sub_re = re.compile(
        r'"publishedfileid"\s+"(\d+)"(?:\s+"time_subscribed"\s+"(\d+)")?'
    )
    for sub_path in userdata.glob('*/ugc/620_subscriptions.vdf'):
        text = sub_path.read_text(encoding='utf-8', errors='ignore')
        for pid, ts in sub_re.findall(text):
            subscribed[pid] = max(subscribed.get(pid, 0), int(ts or 0))

    for cons_path in userdata.glob('*/ugc/consumed.vdf'):
        text = cons_path.read_text(encoding='utf-8', errors='ignore')
        m = re.search(r'"620"\s*\{([^}]*)\}', text, re.S)
        if m:
            consumed.update(re.findall(r'"\d+"\s+"(\d+)"', m.group(1)))
    return subscribed, consumed


def _extract_bsp_bytes(raw: bytes) -> bytes | None:
    if raw[:4] == b'VBSP':
        return raw
    if raw[:4] == b'PK\x03\x04':
        with zipfile.ZipFile(io.BytesIO(raw)) as zf:
            for name in zf.namelist():
                if name.lower().endswith('.bsp'):
                    data = zf.read(name)
                    if data[:4] == b'VBSP':
                        return data
    return None


def _download_to_path(url: str, dest: Path) -> str:
    if not url:
        return 'no_url'
    if dest.is_file() and dest.stat().st_size > 16:
        with dest.open('rb') as fh:
            if fh.read(4) == b'VBSP':
                return 'cached'

    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix('.bsp.tmp')
    try:
        with urllib.request.urlopen(url, timeout=45) as resp:
            raw = resp.read()
        bsp = _extract_bsp_bytes(raw)
        if bsp is None:
            return 'not_bsp'
        tmp.write_bytes(bsp)
        os.replace(tmp, dest)
        return 'ok'
    except Exception:
        tmp.unlink(missing_ok=True)
        return 'fail'


def _download_one(item: dict[str, Any], out_dir: Path, max_bytes: int) -> str:
    pid = item['publishedfileid']
    size = int(item.get('file_size') or 0)
    if max_bytes > 0 and size > max_bytes:
        return 'too_large'
    return _download_to_path(item.get('file_url', ''), out_dir / f'{pid}.bsp')


def download_suite(
    suite_path: Path,
    *,
    maps_dir: Path | None = None,
    api_key: str | None = None,
) -> dict[str, int]:
    """Download every BSP in a benchmark suite JSON into Portal 2 maps/."""
    raw = json.loads(suite_path.read_text(encoding='utf-8'))
    entries = raw['maps'] if isinstance(raw, dict) and 'maps' in raw else raw
    load_dotenv(_REPO / '.env')
    steam_root = Path(os.path.expanduser(os.environ.get('STEAM_ROOT', '~/.steam/root')))
    target_maps = maps_dir or (steam_root / 'steamapps/common/Portal 2/portal2/maps')

    ids = [str(e['id']) for e in entries if e.get('id')]
    by_id = {it['publishedfileid']: it for it in fetch_details(ids, api_key=api_key)}
    counts: dict[str, int] = {}
    for e in entries:
        mid = str(e['id'])
        dest = target_maps / f'{e["map"]}.bsp'
        url = (by_id.get(mid) or {}).get('file_url', '')
        st = _download_to_path(url, dest)
        counts[st] = counts.get(st, 0) + 1
        print(f'  [{st:7s}] {e.get("title", mid)} -> {dest}')
    print(f'Suite download complete ({suite_path}): {counts}')
    return counts


def download_bsps(
    catalog_path: Path,
    out_dir: Path,
    *,
    max_mb: float = 50.0,
    jobs: int = 8,
    limit: int = 0,
) -> dict[str, int]:
    """Resumably download valid VBSP files from a catalog JSONL into out_dir."""
    items = [
        json.loads(line)
        for line in catalog_path.read_text(encoding='utf-8').splitlines()
        if line.strip()
    ]
    if limit > 0:
        items = items[:limit]
    out_dir.mkdir(parents=True, exist_ok=True)
    max_bytes = int(max_mb * 1024 * 1024) if max_mb > 0 else 0

    counts: dict[str, int] = {}
    with ThreadPoolExecutor(max_workers=max(1, jobs)) as pool:
        futs = [pool.submit(_download_one, it, out_dir, max_bytes) for it in items]
        for idx, fut in enumerate(as_completed(futs), 1):
            st = fut.result()
            counts[st] = counts.get(st, 0) + 1
            if idx % 25 == 0 or idx == len(futs):
                print(
                    f'  download {idx}/{len(futs)}: {counts}',
                    file=sys.stderr,
                    flush=True,
                )
    print(f'Download complete ({out_dir}): {counts}')
    return counts


def build_parser() -> argparse.ArgumentParser:
    """Build CLI parser for Workshop metadata fetch and BSP download."""
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest='cmd', required=True)

    f = sub.add_parser('fetch', help='paginate Workshop metadata to JSONL')
    f.add_argument('--limit', type=int, default=1000)
    f.add_argument('--sort', choices=tuple(_SORT_TYPES), default='vote')
    f.add_argument('--delay', type=float, default=0.35)
    f.add_argument('--out', type=Path, default=Path('artifacts/workshop/catalog.jsonl'))

    d = sub.add_parser('download', help='resumably download .bsp files from catalog')
    d.add_argument('catalog', type=Path)
    d.add_argument('--out-dir', type=Path, default=Path('artifacts/workshop/bsps'))
    d.add_argument('--max-mb', type=float, default=50.0)
    d.add_argument('--jobs', type=int, default=8)
    d.add_argument('--limit', type=int, default=0)

    ds = sub.add_parser(
        'download-suite',
        help='install all .bsp files from a suite JSON into Portal 2 maps/',
    )
    ds.add_argument('suite', type=Path)
    ds.add_argument('--maps-dir', type=Path, default=None)
    return ap


def main(argv: list[str] | None = None) -> int:
    """CLI entry point for Portal 2 Steam Workshop fetch and download."""
    args = build_parser().parse_args(argv)
    if args.cmd == 'fetch':
        fetch_catalog(args.out, limit=args.limit, sort=args.sort, delay_s=args.delay)
    elif args.cmd == 'download-suite':
        download_suite(args.suite, maps_dir=args.maps_dir)
    else:
        download_bsps(
            args.catalog,
            args.out_dir,
            max_mb=args.max_mb,
            jobs=args.jobs,
            limit=args.limit,
        )
    return 0


if __name__ == '__main__':
    sys.exit(main())
