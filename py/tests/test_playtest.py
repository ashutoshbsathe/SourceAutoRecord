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
