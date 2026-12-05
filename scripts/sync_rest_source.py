"""Copy rest_source.py from the Reamer Research app (reamer-research-gui) into
this package, with the lines that name where keys and the request cap are set
swapped for this server's settings. Run it after rest_source.py changes there:

    python scripts/sync_rest_source.py [path/to/reamer-research-gui]
"""
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
APP = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE.parent / 'reamer-research-gui'
SRC = APP / 'src' / 'reamer_research_app' / 'rest_source.py'
DEST = HERE / 'src' / 'reamer_research_mcp' / 'rest_source.py'

SWAPS = [
    ("KEYS_AT = 'in Data sources (the button at the top of the app)'\n",
     "KEYS_AT = ('in the MCP server\\'s environment, REAMER_SOURCE_<ID>_KEY with '\n"
     "           'REAMER_SOURCE_<ID>_HOST naming the host it may go to (<ID> is the '\n"
     "           'source id in capitals), or in Data sources in the Reamer Research app')\n"),
    ("CAP_AT = 'in Data sources'\n",
     "CAP_AT = 'with REAMER_SOURCE_MAX_REQUESTS in the MCP server\\'s environment'\n"),
    # the engine may live in another Python (REAMER_PYTHON): same layout, no import needed
    ("from reamer_research.bars import BAR_DTYPE\n",
     "try:\n"
     "    from reamer_research.bars import BAR_DTYPE\n"
     "except ImportError:\n"
     "    BAR_DTYPE = np.dtype([('ts', '<i8'), ('open', '<f8'), ('high', '<f8'), ('low', '<f8'),\n"
     "                          ('close', '<f8'), ('volume', '<f8'), ('notional', '<f8'),\n"
     "                          ('tick_count', '<i8')])\n"),
]


def main():
    text = SRC.read_text(encoding='utf-8')
    for old, new in SWAPS:
        if text.count(old) != 1:
            sys.exit(f'{SRC}: expected one {old.strip()!r}')
        text = text.replace(old, new)
    head = ('# Copied from reamer-research-gui src/reamer_research_app/rest_source.py by\n'
            '# scripts/sync_rest_source.py; change it there and sync, not here.\n')
    DEST.write_text(head + text, encoding='utf-8')
    print(f'wrote {DEST}')


if __name__ == '__main__':
    main()
