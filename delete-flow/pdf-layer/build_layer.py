"""Build pdf-layer.zip: fpdf2, its dependencies and the fonts, for Lambda Python 3.12.

Run on any computer: python build_layer.py
"""

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
PACKAGES = ["fpdf2==2.9.0", "uharfbuzz==0.57.0"]


def main():
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        # Lambda runs on Linux, so ask pip for Linux packages even on Windows or Mac.
        subprocess.run(
            [
                sys.executable, "-m", "pip", "install", *PACKAGES,
                "--target", str(root / "python"),
                "--platform", "manylinux2014_x86_64",
                "--platform", "manylinux_2_28_x86_64",
                "--python-version", "3.12",
                "--implementation", "cp",
                "--only-binary=:all:",
            ],
            check=True,
        )
        shutil.copytree(HERE / "fonts", root / "fonts")
        archive = shutil.make_archive(str(HERE / "pdf-layer"), "zip", root)
    print(f"Created {archive} ({Path(archive).stat().st_size / 1_000_000:.1f} MB)")


if __name__ == "__main__":
    main()
