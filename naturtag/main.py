"""Combined CLI + GUI entry point"""

import sys
from pathlib import Path

# CLI subcommands defined in naturtag/cli.py. These are listed here instead of read from the click
# group, to avoid importing CLI dependencies at GUI startup.
CLI_SUBCOMMANDS = {'tag', 'refresh', 'setup'}
CLI_EXECUTABLE_NAME = 'nt'


def main() -> None:
    """Dispatch to CLI or GUI based on sys.argv.

    If invoked as the ``nt`` executable, always use the CLI.
    If the first non-flag argument is a known CLI subcommand, use the CLI.
    If --help or -h is present without a subcommand, show CLI help.
    Otherwise, launch the GUI.

    Note: The Windows ``naturtag.exe`` is built without a console, so CLI output is not visible
    from it; ``nt.exe`` should be used for the CLI on Windows.
    """
    args = sys.argv[1:]
    invoked_as_cli = Path(sys.argv[0]).stem == CLI_EXECUTABLE_NAME
    first_positional = next((a for a in args if not a.startswith('-')), None)
    has_cli_subcommand = first_positional in CLI_SUBCOMMANDS
    has_help_flag = any(a in ('--help', '-h') for a in args)

    if invoked_as_cli or has_cli_subcommand or has_help_flag:
        from naturtag.cli import main as cli_main

        cli_main()
    else:
        from naturtag.app.app import main as gui_main

        gui_main()


if __name__ == '__main__':
    main()
