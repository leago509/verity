"""Transcript clean-up: removes Whisper's known mistakes, keeps real speech."""

from app.pipeline.cleanup import Stats, clean, collapse_repeats
from app.pipeline.transcribe import Segment


def seg(start, text, logprob=-0.3, no_speech=0.05, ratio=1.4):
    return Segment(start, start + 3, text, avg_logprob=logprob, no_speech_prob=no_speech, compression_ratio=ratio)


def test_made_up_text_over_silence_is_dropped():
    stats = Stats()
    out = clean([seg(0, "Let's start."), seg(3, "Thank you for watching!", logprob=-1.3, no_speech=0.8)], stats)
    assert [s.text for s in out] == ["Let's start."]
    assert stats.silence == 1


def test_low_confidence_stock_phrases_are_dropped_but_real_thanks_kept():
    out = clean([
        seg(0, "Thanks for watching.", logprob=-0.7, no_speech=0.2),  # sign-off made up over noise
        seg(3, "Thank you.", logprob=-0.2, no_speech=0.02),            # someone really said it
        seg(6, "Please subscribe to our channel", logprob=-0.4, no_speech=0.4),
    ])
    assert [s.text for s in out] == ["Thank you."]


def test_repetition_loops_are_collapsed():
    assert collapse_repeats("we will we will we will we will go home") == "we will go home"
    assert collapse_repeats("okay okay okay okay okay") == "okay"
    assert collapse_repeats("no, no, that is fine") == "no, no, that is fine"  # only two: kept
    stats = Stats()
    out = clean([seg(0, "the budget the budget the budget the budget is approved", ratio=3.1)], stats)
    assert out[0].text == "the budget is approved" and stats.loops == 1


def test_duplicate_segments_are_merged():
    stats = Stats()
    out = clean([seg(0, "We meet on Friday."), seg(3.5, "We meet on Friday"), seg(30, "We meet on Friday.")], stats)
    assert len(out) == 2 and out[0].end == 6.5  # the far-away repeat is a real second mention
    assert stats.duplicates == 1


def test_segments_without_confidence_numbers_only_get_safe_fixes():
    out = clean([Segment(0, 2, "Thank you."), Segment(2, 4, "hello hello hello hello there")])
    assert [s.text for s in out] == ["Thank you.", "hello there"]


def test_normal_transcript_is_unchanged():
    segs = [seg(0, "Good afternoon, Professor Nelson."), seg(3, "This is my friend Lucy."), seg(6, "Nice to meet you.")]
    assert clean(segs) == segs


def test_loops_are_removed_from_the_timed_words_too():
    from app.pipeline.transcribe import Segment, Word

    said = "we will we will we will go now please everyone thanks".split()
    s = Segment(0, 11, " ".join(said), words=[Word(i, i + 1, f" {w}") for i, w in enumerate(said)])
    [out] = clean([s])
    assert out.text == "we will go now please everyone thanks"
    assert "".join(w.text for w in out.words).strip() == out.text
    assert out.words[2].start == 6  # "go" keeps its own time
