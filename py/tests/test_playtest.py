"""Offline unit tests for the playtest launcher, review store, and suite export."""

import json
from pathlib import Path

from bsp_recon import playtest
from testchamber.batch import load_map_entries


def _sample_recon(tmp_path: Path) -> Path:
    recs = [
        {
            'id': '101',
            'clean_peti': True,
            'entity_count': 420,
            'delta_z': 64.0,
            'span_xy': 512.0,
            'white_tile_faces': 20,
            'other_portalable_faces': 0,
            'total_puzzle_ents': 1,
            'distinct_mechanics': 1,
            'elements': {'fizzlers': 1},
            'style': 'clean',
            'workshop': {'title': 'No Elements Intro', 'score': 0.96, 'votes_up': 1000},
        },
        {
            'id': '202',
            'clean_peti': True,
            'entity_count': 760,
            'delta_z': 512.0,
            'span_xy': 1024.0,
            'white_tile_faces': 40,
            'other_portalable_faces': 0,
            'total_puzzle_ents': 11,
            'distinct_mechanics': 4,
            'elements': {'cubes': 2, 'lasers': 1, 'catchers': 1, 'fizzlers': 1},
            'style': 'clean',
            'workshop': {'title': 'Laser Logic', 'score': 0.95, 'votes_up': 500},
        },
        {
            'id': '999',
            'clean_peti': False,
            'entity_count': 300,
            'elements': {},
            'workshop': {'title': 'Broken Map', 'score': 0.99, 'votes_up': 9999},
        },
    ]
    p = tmp_path / 'recon.jsonl'
    p.write_text('\n'.join(json.dumps(r) for r in recs) + '\n', encoding='utf-8')
    return p


def test_build_launch_cmd_order_and_demo_toggle() -> None:
    """Verify cheat-safe cvar override order and SAR autorecord flags."""
    cmd_rec, stem = playtest.build_launch_cmd(
        'workshop/sieve/202',
        '202',
        record_demo=True,
        stamp='20261216_070000',
        steam_runtime_sh='/rt/run.sh',
        portal2_sh='/p2/portal2.sh',
    )
    assert stem == '202_20261216_070000'
    assert cmd_rec.index('+r_drawparticles') < cmd_rec.index('+sv_cheats')
    assert cmd_rec.index('+sar_harness') < cmd_rec.index('+sv_cheats')
    assert cmd_rec.index('+sar_record_at') < cmd_rec.index('+map')
    assert cmd_rec[-2:] == ['+map', 'workshop/sieve/202']
    assert '+sar_autorecord' in cmd_rec
    assert cmd_rec[cmd_rec.index('+sar_autorecord') + 1] == '1'

    cmd_no_rec, no_stem = playtest.build_launch_cmd(
        'workshop/sieve/202',
        '202',
        record_demo=False,
        steam_runtime_sh='/rt/run.sh',
        portal2_sh='/p2/portal2.sh',
    )
    assert no_stem is None
    assert cmd_no_rec[cmd_no_rec.index('+sar_autorecord') + 1] == '0'
    assert cmd_no_rec[cmd_no_rec.index('+sar_record_at') + 1] == '-1'


def test_candidates_reviews_and_batch_compatible_export(tmp_path: Path) -> None:
    """Load candidates, save reviews, export suite_v1.json, and parse via batch.py."""
    recon = _sample_recon(tmp_path)
    cands = playtest.load_candidates(recon, shortlist_per_bucket=1)
    assert [c['id'] for c in cands] == ['101', '202']
    assert cands[0]['bucket'] == 'No-Elements'
    assert cands[1]['bucket'] == 'Medium'
    assert all(c['shortlist'] for c in cands)

    reviews_path = tmp_path / 'reviews.json'
    suite_path = tmp_path / 'suite_v1.json'
    state = playtest.PlaytestState(
        cands, reviews_path, suite_path, tmp_path / 'portal2'
    )

    rev = state.save_review(
        '202',
        {
            'verdict': 'include',
            'tier': 'Medium',
            'solved': True,
            'rating': 5,
            'tags': ['clever-aha'],
            'notes': 'Super crisp laser redirect.',
        },
    )
    assert rev['verdict'] == 'include'
    assert playtest.load_reviews(reviews_path)['202']['notes'] == (
        'Super crisp laser redirect.'
    )

    out = state.export()
    assert out['count'] == 1
    entries = load_map_entries(str(suite_path))
    assert len(entries) == 1
    assert entries[0]['id'] == '202'
    assert entries[0]['map'] == 'workshop/sieve/202'
    assert entries[0]['tier'] == 'Medium'


def test_steam_history_and_upvoted_priority_ordering(tmp_path: Path) -> None:
    """Prioritize upvoted > played/subscribed > unplayed and merge local_recon."""
    recon = _sample_recon(tmp_path)
    local_recon = tmp_path / 'local_recon.jsonl'
    local_recon.write_text(
        json.dumps(
            {
                'id': '303',
                'clean_peti': True,
                'entity_count': 600,
                'delta_z': 128.0,
                'span_xy': 512.0,
                'white_tile_faces': 30,
                'other_portalable_faces': 0,
                'total_puzzle_ents': 6,
                'distinct_mechanics': 2,
                'elements': {'cubes': 1, 'floor_buttons': 1, 'fizzlers': 1},
                'style': 'clean',
                'hcontent_file': '777777',
                'map_cmd': 'workshop/777777/1580000000',
                'workshop': {'title': 'Local Banger', 'score': 0.85, 'votes_up': 200},
            }
        )
        + '\n',
        encoding='utf-8',
    )
    ugc = tmp_path / 'steam/userdata/12345/ugc'
    ugc.mkdir(parents=True)
    (ugc / '620_subscriptions.vdf').write_text(
        '"subscribedfiles"\n{\n  "0"\n  {\n'
        '    "publishedfileid" "303"\n'
        '    "time_subscribed" "1700000000"\n  }\n}\n',
        encoding='utf-8',
    )
    (ugc / 'consumed.vdf').write_text(
        '"consumed"\n{\n  "620"\n  {\n    "0" "999888"\n  }\n}\n',
        encoding='utf-8',
    )
    catalog = tmp_path / 'catalog.jsonl'
    catalog.write_text(
        json.dumps({'publishedfileid': '202', 'hcontent_file': '999888'}) + '\n',
        encoding='utf-8',
    )
    upvoted = tmp_path / 'upvoted.txt'
    upvoted.write_text(
        'https://steamcommunity.com/sharedfiles/filedetails/?id=101\n',
        encoding='utf-8',
    )

    cands = playtest.load_candidates(
        recon,
        local_recon_path=local_recon,
        catalog_path=catalog,
        steam_root=tmp_path / 'steam',
        upvoted_path=upvoted,
        shortlist_per_bucket=1,
    )
    # Order: upvoted (101) > subscribed Easy (303) > consumed Medium (202).
    assert [c['id'] for c in cands] == ['101', '303', '202']
    by_id = {c['id']: c for c in cands}
    assert by_id['101']['upvoted'] is True
    assert by_id['303']['played'] is True
    assert by_id['303']['map_cmd'] == 'workshop/777777/1580000000'
    assert by_id['202']['played'] is True
    assert by_id['202']['subscribed'] is False


def test_suite_v1_manifest_and_download_suite_cached(
    tmp_path: Path, monkeypatch
) -> None:
    """Verify tracked benchmarks/suite_v1.json schema and cached download-suite."""
    from bsp_recon import workshop

    suite_path = Path(__file__).resolve().parents[2] / 'benchmarks/suite_v1.json'
    entries = load_map_entries(str(suite_path))
    assert len(entries) == 13
    assert sum(1 for e in entries if e.get('scored', True)) == 12
    assert entries[-1]['id'] == '2057494469' and entries[-1].get('scored') is False
    assert any(e['id'] == '3750451721' for e in entries)
    assert all(e['map'].startswith('workshop/') and e.get('tier') for e in entries)

    maps_dir = tmp_path / 'maps'
    mini = tmp_path / 'mini.json'
    mini.write_text(
        json.dumps({'maps': [{'id': '123', 'map': 'workshop/abc/123', 'title': 'T'}]}),
        encoding='utf-8',
    )
    bsp = maps_dir / 'workshop/abc/123.bsp'
    bsp.parent.mkdir(parents=True)
    bsp.write_bytes(b'VBSP\x15\x00\x00\x00' + b'\x00' * 32)
    monkeypatch.setattr(
        workshop,
        'fetch_details',
        lambda ids, api_key=None: [
            {'publishedfileid': '123', 'file_url': 'https://example.invalid/123.bsp'}
        ],
    )
    counts = workshop.download_suite(mini, maps_dir=maps_dir, api_key='dummy')
    assert counts == {'cached': 1}
