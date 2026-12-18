"""Resolution of local model weights.

Models are always loaded from ``models/hf/<org>--<name>`` (see scripts/download_models.py). The
application never downloads weights at runtime: a missing model is a clear configuration error,
not a silent multi-hundred-megabyte download on a user request.
"""

from __future__ import annotations

from pathlib import Path

from app.core.errors import ServiceUnavailableError


class ModelNotAvailableError(ServiceUnavailableError):
    code = "model_not_available"


def local_model_dir(model_name: str, hf_dir: Path) -> Path:
    """Return the local directory for ``model_name`` (``org/name`` or an absolute path)."""
    candidate = Path(model_name)
    path = candidate if candidate.is_absolute() else hf_dir / model_name.replace("/", "--")
    if not path.is_dir():
        raise ModelNotAvailableError(
            f"Model '{model_name}' is not downloaded (expected at {path.name}). "
            "Run: cd backend && uv run python ../scripts/download_models.py"
        )
    return path
