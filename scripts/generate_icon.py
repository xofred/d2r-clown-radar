"""Generate `build/icon.ico` before running PyInstaller."""

from __future__ import annotations

from pathlib import Path
import sys

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from assets.icon import save_windows_ico


def main() -> None:
    target = REPO_ROOT / "build" / "icon.ico"
    save_windows_ico(target)
    print(f"Generated Windows icon: {target}")


if __name__ == "__main__":
    main()
