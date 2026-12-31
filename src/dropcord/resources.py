import sys
from pathlib import Path

from .errors import DropError, Exit


def bundled_path(component: str, name: str) -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys._MEIPASS).resolve() / component / name  # type: ignore[attr-defined]
    inputs = Path(__file__).resolve().parents[2] / ".build" / "inputs"
    if component == "ffmpeg":
        return next((inputs / component).glob(f"*/bin/{name}"), inputs / component / name)
    return inputs / "chromium" / "chrome-headless-shell-win64" / name


def require_component(component: str, name: str) -> Path:
    path = bundled_path(component, name)
    if not path.is_file():
        raise DropError(
            Exit.DEPENDENCY, f"The package is missing {name}. Re-extract the full Windows package."
        )
    return path
