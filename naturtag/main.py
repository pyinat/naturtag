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
    If any non-flag argument matches a known CLI subcommand, use the CLI.
    If --help or -h is present without a subcommand, show CLI help.
    Otherwise, launch the GUI.
    """
    args = sys.argv[1:]
    invoked_as_cli = Path(sys.argv[0]).stem == CLI_EXECUTABLE_NAME
    has_cli_subcommand = any(a in CLI_SUBCOMMANDS for a in args if not a.startswith('-'))
    has_help_flag = any(a in ('--help', '-h') for a in args)

    if invoked_as_cli or has_cli_subcommand or has_help_flag:
        from naturtag.cli import main as cli_main

        cli_main()
    else:
        from naturtag.app.app import main as gui_main

        gui_main()


if __name__ == '__main__':
    main()
