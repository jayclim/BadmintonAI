"""Pick the torch device, so the same commands run on a CUDA box, a Mac or plain CPU."""

from __future__ import annotations


def best() -> str:
    try:
        import torch
    except ImportError:         # analytics and tests run without it
        return "cpu"
    if torch.cuda.is_available():
        return "cuda"
    return "mps" if torch.backends.mps.is_available() else "cpu"


def empty_cache() -> None:
    """Release cached accelerator memory between chunks. Never fails a run."""
    try:
        import torch
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
        elif torch.backends.mps.is_available():
            torch.mps.empty_cache()
    except Exception:
        pass
