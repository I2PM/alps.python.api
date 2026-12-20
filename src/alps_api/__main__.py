"""``python -m alps_api convert|hash ...``: the library's command line (see alps_api.cli)."""

import sys

from .cli import main

sys.exit(main())
