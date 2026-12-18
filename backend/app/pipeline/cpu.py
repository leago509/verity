"""CPU settings shared by the PyTorch models (pyannote, Sentence-BERT, the NLI model).

PyTorch and CTranslate2 (faster-whisper) pick a thread count on their own, and inside Docker
that is often fewer cores than the machine has. CPU_THREADS sets it explicitly; 0 means "all
cores this container can use".
"""

import logging
import os

log = logging.getLogger(__name__)


def cpu_threads() -> int:
    wanted = int(os.environ.get("CPU_THREADS", "0") or 0)
    if wanted > 0:
        return wanted
    try:
        return len(os.sched_getaffinity(0))  # respects Docker CPU limits
    except AttributeError:  # not on Linux
        return os.cpu_count() or 1


_configured = False


def configure_torch() -> None:
    """Call once before running a PyTorch model. Safe to call again."""
    global _configured
    if _configured:
        return
    import torch

    n = cpu_threads()
    torch.set_num_threads(n)
    _configured = True
    log.info("torch using %d CPU threads", n)
