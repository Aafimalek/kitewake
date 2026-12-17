"""Ship license text from the packages selected by the build."""

import shutil
import sys
from importlib import metadata
from pathlib import Path

root = Path(sys.argv[1]) / "licenses"
shutil.copyfile(Path(sys.base_prefix) / "LICENSE.txt", root / "Python.txt")
with (root / "NOTICE.txt").open("w", encoding="utf8") as out:
    print(
        "Kitewake is based on Freefall by walidboulanouar and the Freefall contributors. See CREDITS.md and LICENSE.txt.",
        file=out,
    )
    print("Kitewake uses unmodified, dynamically linked Qt and PySide6 under LGPLv3.", file=out)
    print("You may replace those libraries and debug modifications. See LGPL-3.0.txt and GPL-3.0.txt.", file=out)
    print("Qt source: https://download.qt.io/official_releases/qt/6.12/6.12.1/", file=out)
    print("PySide source: https://code.qt.io/cgit/pyside/pyside-setup.git/tag/?h=v6.12.1", file=out)
    print("Build environment inventory (includes build and test tools):", file=out)
    for dist in sorted(metadata.distributions(), key=lambda d: d.name):
        print(dist.name, dist.version, dist.metadata.get("License-Expression", ""), file=out)
        for f in dist.files or []:
            if f.name.lower().startswith(("license", "licence", "copying", "notice")) and f.locate().is_file():
                dest = root / dist.name
                dest.mkdir(exist_ok=True)
                shutil.copyfile(f.locate(), dest / f.name)
