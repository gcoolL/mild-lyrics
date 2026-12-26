"""python3 mild-lyrics/lyric_doc <command>; see cli.py."""

import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from lyric_doc.cli import main  # noqa: E402

main()
