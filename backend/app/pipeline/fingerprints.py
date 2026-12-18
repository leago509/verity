"""Makes pyannote's voice fingerprints (speaker embeddings) cheaper, with the same result.

pyannote listens to the recording in 10-second windows and, in each one, takes a voice
fingerprint for each of up to three people. The slow part, a neural network run over the whole
window, does not depend on the person. Only the last, cheap step does (it averages the parts
where that person talks). pyannote 4 runs the slow part again for every person, on identical
audio. Here it runs once per window and is reused.

On a 2-core CPU this took a third of the time (12 s -> 4 s for 20 windows).
"""

import logging

log = logging.getLogger(__name__)


def share_windows(model) -> bool:
    """Changes the fingerprint model in place. Returns False, leaving the model as it was, if
    it does not have the two separate steps this needs (a different or much newer model)."""
    if getattr(model, "_shares_windows", False):
        return True
    if not (hasattr(model, "forward_frames") and hasattr(model, "forward_embedding")):
        log.warning("%s has no separate steps, fingerprints will not be shared", type(model).__name__)
        return False

    import torch

    original = model.forward

    def forward(waveforms, weights=None):
        if weights is None or weights.dim() != 2 or len(waveforms) < 2:
            return original(waveforms, weights=weights)
        # pyannote sends the same window several times in a row, once per person
        first: list[int] = []  # where each different window starts
        which: list[int] = []  # for every row, the window it belongs to
        for i in range(len(waveforms)):
            if not first or not torch.equal(waveforms[i], waveforms[first[-1]]):
                first.append(i)
            which.append(len(first) - 1)
        frames = model.forward_frames(waveforms[first])
        return model.forward_embedding(frames[which], weights=weights)

    model.forward = forward
    model._shares_windows = True
    return True


def unshare_windows(model) -> None:
    """Back to pyannote's own behaviour (the benchmark compares the two)."""
    if getattr(model, "_shares_windows", False):
        del model.forward  # uncovers the class's own method
        model._shares_windows = False
