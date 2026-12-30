from unittest.mock import patch

from naturtag.app.self_test import CHECKS, run_self_test


def test_run_self_test(qapp, capsys):
    assert run_self_test() == 0
    output = capsys.readouterr().out
    for name in CHECKS:
        assert f'PASS {name}:' in output
    assert f'{len(CHECKS)}/{len(CHECKS)} checks passed' in output


def test_run_self_test__missing_taxonomy_archive(qapp, capsys, tmp_path):
    """A missing taxonomy archive should fail the archive and database checks, and still run the
    remaining checks
    """
    missing_archive = tmp_path / 'taxonomy.tar.gz'
    with (
        patch('naturtag.app.self_test.PACKAGED_TAXON_DB', missing_archive),
        patch('naturtag.storage.setup.PACKAGED_TAXON_DB', missing_archive),
    ):
        assert run_self_test() == 1

    output = capsys.readouterr().out
    assert 'FAIL taxonomy archive:' in output
    assert 'FAIL database:' in output
    assert 'PASS rawpy:' in output
    assert 'PASS qt plugins:' in output
    assert f'{len(CHECKS) - 2}/{len(CHECKS)} checks passed' in output
