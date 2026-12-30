from unittest.mock import patch

import pytest

from naturtag import cli
from naturtag.main import CLI_SUBCOMMANDS, main


def test_cli_subcommands__match_cli_group():
    """The hardcoded subcommand list should stay in sync with the commands defined in the CLI"""
    assert CLI_SUBCOMMANDS == set(cli.main.commands)


@pytest.mark.parametrize(
    'argv, expected_cli',
    [
        (['naturtag'], False),
        (['naturtag', '--version'], False),
        (['naturtag', '-v'], False),
        (['naturtag', 'tag', 'image.jpg'], True),
        (['naturtag', '-v', 'refresh'], True),
        (['naturtag', 'setup', 'db'], True),
        (['naturtag', '-style', 'fusion', 'tag'], False),
        (['naturtag', '--help'], True),
        (['naturtag', '-h'], True),
        (['/opt/naturtag/nt'], True),
        (['nt', '--version'], True),
        (['nt.exe'], True),
    ],
)
def test_main__dispatch(argv, expected_cli):
    with (
        patch('sys.argv', argv),
        patch('naturtag.cli.main') as mock_cli,
        patch('naturtag.app.app.main') as mock_gui,
    ):
        main()

    assert mock_cli.called is expected_cli
    assert mock_gui.called is not expected_cli
