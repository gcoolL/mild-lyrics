"""python3 mild-lyrics/review *.ttml"""

import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from review.run import main  # noqa: E402

raise SystemExit(main(sys.argv[1:]))
