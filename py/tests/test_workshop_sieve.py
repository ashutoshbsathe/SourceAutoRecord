"""Offline unit tests for Steam Workshop metadata normalization and BSP sieve."""

import io
import struct
import zipfile
from pathlib import Path

from bsp_recon import sieve
from bsp_recon import workshop


def test_workshop_normalize_and_extract_bsp() -> None:
    """Normalize Workshop payload and extract raw or zip-wrapped VBSP bytes."""
    item = workshop.normalize_item(
        {
            'publishedfileid': '99649190',
            'title': 'Chainbuilder',
            'file_size': 5326804,
            'file_url': 'https://example.invalid/map.bsp',
            'vote_data': {'votes_up': 100, 'votes_down': 2, 'score': 0.98},
            'tags': [{'tag': 'Singleplayer'}, {'tag': 'Fizzler'}],
        }
    )
    assert item['publishedfileid'] == '99649190'
    assert item['votes_up'] == 100
    assert item['tags'] == ['Singleplayer', 'Fizzler']

    raw_bsp = b'VBSP\x15\x00\x00\x00' + b'\x00' * 32
    assert workshop._extract_bsp_bytes(raw_bsp) == raw_bsp
    assert workshop._extract_bsp_bytes(b'NOT_A_BSP') is None

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w') as zf:
        zf.writestr('readme.txt', b'hi')
        zf.writestr('maps/test.bsp', raw_bsp)
    assert workshop._extract_bsp_bytes(buf.getvalue()) == raw_bsp


def test_sieve_header_compression_nuts_and_buckets(tmp_path: Path) -> None:
    """Verify compressed-lump detection, VScript allowlist, and curation buckets."""
    hdr = bytearray(8 + 64 * 16)
    struct.pack_into('<4si', hdr, 0, b'VBSP', 21)
    clean_bsp = tmp_path / 'clean.bsp'
    clean_bsp.write_bytes(bytes(hdr))
    assert sieve.has_compressed_panel_lumps(clean_bsp) == (21, False)

    # Mark lump 7 (FACES) with non-zero fourCC (LZMA compressed).
    struct.pack_into('<4i', hdr, 8 + 7 * 16, 1024, 512, 0, 1280)
    lzma_bsp = tmp_path / 'lzma.bsp'
    lzma_bsp.write_bytes(bytes(hdr))
    assert sieve.has_compressed_panel_lumps(lzma_bsp) == (21, True)

    assert sieve._is_benign_nut('scripts/vscripts/bee2/mon_camera_args.nut') is True
    assert sieve._is_benign_nut('scripts/vscripts/bee2/piston/common.nut') is True
    assert sieve._is_benign_nut('scripts/vscripts/inject/inject_abc.nut') is False
    assert sieve._is_benign_nut('scripts/vscripts/hmw/sendificator.nut') is False
    assert sieve._is_benign_nut('scripts/vscripts/bee2/death_fizz.nut') is False
    assert (
        sieve._normalize_mat('maps/12345/plastic/plasticwall004a_-128_64_0').startswith(
            sieve._NON_PORTAL_MAT_PREFIXES
        )
        is True
    )
    assert (
        sieve._normalize_mat('maps/12345/glass/glasswindow007a_0_0_0').startswith(
            sieve._NON_PORTAL_MAT_PREFIXES
        )
        is True
    )

    base = {
        'clean_peti': True,
        'no_elements': False,
        'entity_count': 500,
        'delta_z': 0,
        'white_tile_faces': 12,
    }
    assert (
        sieve.classify_bucket({**base, 'distinct_mechanics': 2, 'total_puzzle_ents': 4})
        == 'Easy'
    )
    assert (
        sieve.classify_bucket(
            {
                **base,
                'elements': {'fizzlers': 1},
                'total_puzzle_ents': 1,
            }
        )
        == 'No-Elements'
    )
    assert (
        sieve.classify_bucket(
            {**base, 'distinct_mechanics': 4, 'total_puzzle_ents': 10}
        )
        == 'Medium'
    )
    assert (
        sieve.classify_bucket(
            {**base, 'distinct_mechanics': 6, 'total_puzzle_ents': 15}
        )
        == 'Hard-Tricky'
    )
    assert (
        sieve.classify_bucket(
            {**base, 'distinct_mechanics': 6, 'total_puzzle_ents': 22}
        )
        == 'Hard-Large'
    )
    assert sieve.classify_bucket({'clean_peti': False}) == 'rejected'

    rep = sieve.format_report(
        [
            {
                'id': '123',
                'clean_peti': True,
                'no_elements': True,
                'style': 'clean',
                'distinct_mechanics': 0,
                'total_puzzle_ents': 0,
                'entity_count': 240,
                'delta_z': 128.0,
                'elements': {'cubes': 0},
                'workshop': {'title': 'No Elements #1', 'score': 0.95, 'votes_up': 500},
            }
        ]
    )
    assert '## No-Elements' in rep
    assert 'No Elements #1' in rep
