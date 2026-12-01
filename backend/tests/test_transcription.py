"""B5: transcription logic with the fake Whisper model. No real model is ever built."""

import wave
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from tala import config
from tala import transcription as t
from tala.storage import RawSegment, StoredSegment
from tests.fakes.whisper import FakeWhisperModel, seg


@pytest.fixture(autouse=True)
def _clean_cache(monkeypatch: pytest.MonkeyPatch) -> None:
    t.clear_model_cache()
    monkeypatch.setattr(t, "_cuda_available", lambda: False)  # same result on any PC


def run(
    model: FakeWhisperModel,
    name: str,
    track: t.Track,
    events: list[tuple[str, int, int]] | None = None,
) -> list[RawSegment]:
    cb = (lambda *a: events.append(a)) if events is not None else None
    return t.transcribe_track(model, Path(name), track, None, cb)


def test_tracks_become_me_and_others_and_merge_in_time_order(
    fake_whisper: FakeWhisperModel,
) -> None:
    m = t.load_whisper("small")
    res = t.build_transcript(
        {"me": run(m, "mic.wav", "me"), "others": run(m, "computer.wav", "others")}
    )
    assert [s.speaker for s in res.segments] == ["me", "others", "me"]
    assert [s.start_s for s in res.segments] == sorted(s.start_s for s in res.segments)
    assert all(s.end_s > s.start_s for s in res.segments)
    assert fake_whisper.calls[0][1]["language"] is None  # None = auto-detect


def test_format_uses_fixed_labels() -> None:
    segs = [
        StoredSegment(3725.0, 3730.0, "me", "Hi"),
        StoredSegment(3731.0, 3733.0, "others", "Yo"),
    ]
    assert t.format_transcript(segs) == "[01:02:05] Me: Hi\n[01:02:11] Others: Yo\n"


def test_speaker_keys_do_not_depend_on_your_name(
    fake_whisper: FakeWhisperModel, monkeypatch: pytest.MonkeyPatch
) -> None:
    def keys() -> set[str]:
        m = t.load_whisper("small")
        raw: dict[t.Track, list[RawSegment]] = {
            "me": run(m, "mic.wav", "me"),
            "others": run(m, "computer.wav", "others"),
        }
        return {s.speaker for s in t.build_transcript(raw).segments}

    before = keys()
    config.update_settings({"your_name": "Maria"})
    assert keys() == before == {"me", "others"}


def test_echo_lines_dropped_but_other_mic_lines_kept() -> None:
    raw: dict[t.Track, list[RawSegment]] = {
        "me": [
            RawSegment(10, 14, "we ship on friday"),
            RawSegment(30, 33, "totally different words here"),
        ],
        "others": [RawSegment(10.5, 14, "we ship on friday")],
    }
    res = t.build_transcript(raw)
    assert [s.text for s in res.segments if s.speaker == "me"] == ["totally different words here"]


def test_talk_time_after_echo_before_merge() -> None:
    raw: dict[t.Track, list[RawSegment]] = {
        "me": [
            RawSegment(0, 2, "one two"),
            RawSegment(2.5, 4, "three four five"),
        ],  # merged into one line
        "others": [RawSegment(100, 110, "echo")],
    }
    res = t.build_transcript(raw)
    assert len(res.segments) == 2
    assert res.talk_s == {"me": 3.5, "others": 10.0}  # 2 + 1.5, the 0.5 s gap is not counted
    assert res.words == {"me": 5, "others": 1}


def test_merge_joins_same_speaker_within_gap_only() -> None:
    a = StoredSegment(0, 1, "me", "a")
    near = StoredSegment(1.2, 2, "me", "b")
    far = StoredSegment(10, 11, "me", "c")
    other = StoredSegment(12, 13, "others", "d")
    assert [s.text for s in t.merge_segments([far, other, near, a])] == ["a b", "c", "d"]


def test_progress_rises_and_reports_words(fake_whisper: FakeWhisperModel) -> None:
    ev: list[tuple[str, int, int]] = []
    run(t.load_whisper("small"), "mic.wav", "me", ev)
    pcts = [p for _, p, _ in ev]
    assert pcts == sorted(pcts) and pcts[0] == 0 and pcts[-1] == 100
    assert 100 not in pcts[:-1]  # 100 only after the generator finished
    assert {tr for tr, _, _ in ev} == {"me"}
    assert ev[-1][2] == 19  # words in both mic lines


def test_oom_midway_keeps_partial_and_says_where() -> None:
    segs = [seg(0, 40, " first part"), seg(40, 80, " second"), seg(80, 100, " third")]
    m = FakeWhisperModel(segments_by_file={"computer.wav": segs}, fail_after=2)
    with pytest.raises(t.TranscriptionFailed) as ei:
        run(m, "computer.wav", "others")
    e = ei.value
    assert (e.code, e.track, e.percent) == (t.WHISPER_OUT_OF_MEMORY, "others", 80)
    assert [p.text for p in e.partial] == ["first part", "second"]


@pytest.mark.parametrize(
    ("exc", "code"),
    [
        (RuntimeError("CUDA failed with error out of memory"), t.WHISPER_OUT_OF_MEMORY),
        (RuntimeError("std::bad_alloc"), t.WHISPER_OUT_OF_MEMORY),
        (RuntimeError("something else broke"), t.TRANSCRIPTION_ERROR),
        (ValueError("out of memory"), t.TRANSCRIPTION_ERROR),  # only Runtime/MemoryError count
    ],
)
def test_error_classification(exc: Exception, code: str) -> None:
    class Boom:
        def transcribe(self, *_a: object, **_k: object) -> None:
            raise exc

    with pytest.raises(t.TranscriptionFailed) as ei:
        t.transcribe_track(Boom(), Path("mic.wav"), "me", "en")
    assert (ei.value.code, ei.value.track, ei.value.percent) == (code, "me", 0)


def test_empty_track_gives_no_lines_and_no_crash() -> None:
    ev: list[tuple[str, int, int]] = []
    assert run(FakeWhisperModel(), "mic.wav", "me", ev) == []
    assert ev[-1] == ("me", 100, 0)
    assert t.build_transcript({}).segments == []


def test_blank_text_segments_skipped() -> None:
    m = FakeWhisperModel(segments_by_file={"mic.wav": [seg(0, 1, "   "), seg(1, 2, " hi there")]})
    assert [r.text for r in run(m, "mic.wav", "me")] == ["hi there"]


def _wav(path: Path, amp: int) -> Path:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(int(amp).to_bytes(2, "little", signed=True) * 16000)
    return path


def test_wav_has_sound(tmp_path: Path) -> None:
    assert not t.wav_has_sound(_wav(tmp_path / "s.wav", 0))
    assert t.wav_has_sound(_wav(tmp_path / "l.wav", 12000))
    (tmp_path / "bad.wav").write_bytes(b"not a wav")
    assert t.wav_has_sound(tmp_path / "bad.wav")  # not a plain WAV: let Whisper decide


def test_load_uses_models_dir_local_only_and_cache(monkeypatch: pytest.MonkeyPatch) -> None:
    built: list[tuple[tuple[object, ...], dict[str, object]]] = []

    def build(*a: object, **k: object) -> NS:
        built.append((a, k))
        return NS()

    monkeypatch.setattr("faster_whisper.WhisperModel", build)
    monkeypatch.setattr(t, "_cuda_available", lambda: False)
    a = t.load_whisper("base", local_files_only=True)
    assert t.load_whisper("base", local_files_only=True) is a and len(built) == 1
    args, kw = built[0]
    assert args == ("base",)
    assert kw["device"] == "cpu" and kw["compute_type"] == "int8" and kw["local_files_only"] is True
    assert Path(str(kw["download_root"])) == config.data_dir() / "models"


def test_cuda_falls_back_to_cpu(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []

    def build(name: str, **kw: object) -> NS:
        calls.append(str(kw["device"]))
        if kw["device"] == "cuda":
            raise RuntimeError("no cuda libs")
        return NS()

    monkeypatch.setattr("faster_whisper.WhisperModel", build)
    monkeypatch.setattr(t, "_cuda_available", lambda: True)
    t.load_whisper("small")
    assert calls == ["cuda", "cpu"]


def test_cpu_failure_is_not_retried(monkeypatch: pytest.MonkeyPatch) -> None:
    def build(*_a: object, **_k: object) -> None:
        raise OSError("model files missing")

    monkeypatch.setattr("faster_whisper.WhisperModel", build)
    monkeypatch.setattr(t, "_cuda_available", lambda: False)
    with pytest.raises(OSError):
        t.load_whisper("small", local_files_only=True)


def test_installed_pyav_can_decode_a_wav_for_faster_whisper(tmp_path: Path) -> None:
    """The fakes skip real decoding, so check the real PyAV + faster-whisper pair (no model)."""
    from faster_whisper.audio import decode_audio

    p = _wav(tmp_path / "a.wav", 0)
    assert len(decode_audio(str(p))) == 16000
