"""AI pipeline stages. Each stage is a plain function so it is easy to test on its own;
tasks.py runs them in order and records progress on the meeting."""


class PipelineError(Exception):
    """A problem with the recording itself (no audio, no speech, ffmpeg missing ...).
    The message is shown to the user as the meeting's failure reason, so keep it readable."""
