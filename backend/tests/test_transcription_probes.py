"""B5 probes: edge cases of the transcription logic, including tests that pin known limits.

No real model, no sleeps, no network. Threads are coordinated with events and a barrier only.
"""

import struct
import threading
import wave
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from tala import transcription as t
from tala.storage import RawSegment, StoredSegment
from tests.fakes.whisper import FakeWhisperModel, seg
from tests.helpers import run_threads


@pytest.fixture(autouse=True)
def _clean_cache() -> None:
    t.clear_model_cache()


def S(start: float, end: float, speaker: str, text: str) -> StoredSegment:  # noqa: N802
    return StoredSegment(start, end, speaker, text)


def run_track(
    segs: list[NS],
    duration: float | None | str = "auto",
    events: list[tuple[str, int, int]] | None = None,
) -> list[RawSegment]:
    """Run transcribe_track on a model whose info.duration is `duration` ('auto' = last end)."""

    class M:
        def transcribe(self, _p: str, **_k: object) -> tuple[list[NS], NS]:
            info = (
                NS()
                if duration == "missing"
                else NS(duration=segs[-1].end if duration == "auto" else duration)
            )
            return segs, info

    cb = (lambda *a: events.append(a)) if events is not None else None
    return t.transcribe_track(M(), Path("mic.wav"), "me", None, cb)


# ---------- remove_echo: prototype fidelity and edges ----------


def test_echo_pad_window_is_exclusive_at_exactly_1_5_seconds() -> None:
    mic = [S(10, 12, "me", "we ship on friday")]
    just_outside = [S(13.5, 15, "others", "we ship on friday")]  # starts exactly end + pad
    just_inside = [S(13.49, 15, "others", "we ship on friday")]
    assert t.remove_echo(mic, just_outside) == mic
    assert t.remove_echo(mic, just_inside) == []
    before_outside = [S(5, 8.5, "others", "we ship on friday")]  # ends exactly start - pad
    before_inside = [S(5, 8.51, "others", "we ship on friday")]
    assert t.remove_echo(mic, before_outside) == mic
    assert t.remove_echo(mic, before_inside) == []


def test_echo_ignores_case_and_punctuation() -> None:
    mic = [S(10, 12, "me", "We SHIP, on Friday!")]
    others = [S(10, 12, "others", "we ship on friday.")]
    assert t.remove_echo(mic, others) == []


def test_echo_min_match_is_inclusive_at_sixty_percent() -> None:
    mic = [S(10, 12, "me", "alpha bravo charlie delta echo")]
    three_of_five = [S(10, 12, "others", "alpha bravo charlie xray yankee")]
    two_of_five = [S(10, 12, "others", "alpha bravo xray yankee zulu")]
    assert t.remove_echo(mic, three_of_five) == []
    assert t.remove_echo(mic, two_of_five) == mic


def test_echo_never_drops_computer_audio_and_keeps_mic_when_others_empty() -> None:
    mic = [S(10, 12, "me", "hello there everyone")]
    assert t.remove_echo(mic, []) == mic
    raw: dict[t.Track, list[RawSegment]] = {
        "me": [RawSegment(10, 12, "hello there everyone")],
        "others": [RawSegment(10, 12, "hello there everyone")],
    }
    res = t.build_transcript(raw)
    assert [s.speaker for s in res.segments] == ["others"]  # echo copy of mic dropped, others kept


def test_remove_echo_and_merge_do_not_mutate_inputs() -> None:
    mic = [S(10, 12, "me", "a b c"), S(0, 1, "me", "x y z")]
    others = [S(10, 12, "others", "a b c")]
    mic_copy, others_copy = list(mic), list(others)
    t.remove_echo(mic, others)
    t.merge_segments(mic)
    assert mic == mic_copy and others == others_copy
    raw: dict[t.Track, list[RawSegment]] = {"me": [RawSegment(1, 2, "hi")], "others": []}
    t.build_transcript(raw)
    assert raw == {"me": [RawSegment(1, 2, "hi")], "others": []}


def test_short_real_mic_reply_is_not_treated_as_echo() -> None:
    mic = [S(100.0, 100.5, "me", "Yes.")]
    others = [S(98.0, 101.0, "others", "Are we all agreed? Yes, let's go ahead.")]
    assert t.remove_echo(mic, others) == mic


def test_real_short_echo_is_still_dropped() -> None:
    mic = [S(100.0, 100.5, "me", "Yes.")]
    assert t.remove_echo(mic, [S(99.8, 100.4, "others", "Yes.")]) == []
    two = [S(100.0, 100.8, "me", "Okay, thanks")]
    assert t.remove_echo(two, [S(99.5, 101.0, "others", "okay thanks!")]) == []


def test_short_reply_matching_only_a_combination_of_lines_is_kept() -> None:
    mic = [S(10, 11, "me", "Yes.")]
    others = [S(9, 10, "others", "Yes we can"), S(10, 11, "others", "Yes it is")]
    assert t.remove_echo(mic, others) == mic  # no single line matches as a whole


def test_echo_removal_logs_a_count_but_never_the_text(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level("DEBUG", logger="tala")
    mic = [S(10, 12, "me", "secret budget figure here")]
    others = [S(10, 12, "others", "secret budget figure here")]
    assert t.remove_echo(mic, others) == []
    assert "Removed 1 echo lines" in caplog.text
    assert "secret" not in caplog.text


def test_known_limit_interjection_of_common_words_is_dropped_as_echo() -> None:
    # KNOWN LIMITATION: 3+ words are matched in order but not contiguously against all nearby
    # computer text (prototype rule), so a mic line made of common words can be dropped.
    mic = [S(10, 12, "me", "so we can do that")]
    others = [S(5, 20, "others", "so then we all agreed that we can do this and that is great")]
    assert t.remove_echo(mic, others) == []


def test_echo_matches_across_curly_and_straight_apostrophes() -> None:
    mic = [S(10, 12, "me", "I don’t know")]
    others = [S(10, 12, "others", "I don't know")]
    assert t.remove_echo(mic, others) == []


def test_echo_removal_scales_to_a_very_long_meeting() -> None:
    n = 1500  # about two hours of back-and-forth, every mic line an echo
    mic = [S(i * 4.0, i * 4.0 + 3, "me", f"line number {i} about the plan") for i in range(n)]
    others = [
        S(i * 4.0, i * 4.0 + 3, "others", f"line number {i} about the plan") for i in range(n)
    ]
    assert t.remove_echo(mic, others) == []


# ---------- merge / build_transcript ----------


def test_merge_gap_boundary_overlap_and_unsorted_input() -> None:
    joined = t.merge_segments([S(0, 2, "me", "a"), S(3.5, 4, "me", "b")])  # gap exactly 1.5
    assert [(s.start_s, s.end_s, s.text) for s in joined] == [(0, 4, "a b")]
    apart = t.merge_segments([S(0, 2, "me", "a"), S(3.6, 4, "me", "b")])
    assert len(apart) == 2
    overlap = t.merge_segments([S(1, 9, "me", "long"), S(2, 3, "me", "inside")])
    assert [(s.start_s, s.end_s) for s in overlap] == [(1, 9)]  # end never shrinks
    assert [
        s.text for s in t.merge_segments([S(2, 3, "me", "second"), S(0, 1, "me", "first")])
    ] == ["first second"]


def test_other_speaker_in_between_stops_a_merge() -> None:
    out = t.merge_segments([S(0, 2, "me", "a"), S(2, 3, "others", "x"), S(3, 4, "me", "b")])
    assert [s.speaker for s in out] == ["me", "others", "me"]


def test_talk_time_never_negative() -> None:
    raw: dict[t.Track, list[RawSegment]] = {"me": [RawSegment(10, 4, "backwards")], "others": []}
    assert t.build_transcript(raw).talk_s["me"] >= 0


def test_words_and_talk_exclude_echo_lines_and_count_only_kept_text() -> None:
    raw: dict[t.Track, list[RawSegment]] = {
        "me": [RawSegment(0, 3, "we ship friday"), RawSegment(60, 62, "my own idea here")],
        "others": [RawSegment(0, 3, "we ship friday")],
    }
    res = t.build_transcript(raw)
    assert res.words == {"me": 4, "others": 3}
    assert res.talk_s == {"me": 2, "others": 3}


# ---------- formatting, unicode ----------


@pytest.mark.parametrize(
    ("seconds", "text"),
    [(0, "00:00:00"), (59.999, "00:00:59"), (3600, "01:00:00"), (360000, "100:00:00")],
)
def test_fmt_time(seconds: float, text: str) -> None:
    assert t.fmt_time(seconds) == text


def test_format_keeps_unicode_and_rtl_text_untouched() -> None:
    text = "שלום עולם مرحبا 今日は 😀"
    out = t.format_transcript([S(65, 70, "others", text)])
    assert out == f"[00:01:05] Others: {text}\n"


def test_count_words_rtl_and_extra_whitespace() -> None:
    assert t.count_words("مرحبا بالعالم  كيف\tحالك\n") == 4
    assert t.count_words("") == 0


def test_count_words_for_unspaced_scripts() -> None:
    assert t.count_words("今日は会議を始めましょう") > 1


def test_format_empty_transcript_is_empty() -> None:
    assert t.format_transcript([]) == ""


# ---------- transcribe_track ----------


def test_transcribe_passes_prototype_kwargs_and_string_path() -> None:
    m = FakeWhisperModel(segments_by_file={"mic.wav": [seg(0, 1, " hi")]})
    t.transcribe_track(m, Path("C:/x/mic.wav"), "me", "en")
    path, kw = m.calls[0]
    assert path.replace("\\", "/") == "C:/x/mic.wav"
    assert kw == {
        "language": "en",
        "vad_filter": True,
        "beam_size": 5,
        "condition_on_previous_text": False,
    }


@pytest.mark.parametrize("duration", [0, None, "missing"])
def test_progress_survives_missing_or_zero_duration(duration: float | None | str) -> None:
    ev: list[tuple[str, int, int]] = []
    out = run_track([seg(0, 30, " one"), seg(30, 90, " two")], duration, ev)
    pcts = [p for _, p, _ in ev]
    assert len(out) == 2
    assert pcts == sorted(pcts) and pcts[-1] == 100 and max(pcts[:-1]) <= 99


def test_segments_overrunning_duration_are_capped_at_99_until_done() -> None:
    ev: list[tuple[str, int, int]] = []
    run_track([seg(0, 150, " long")], 100, ev)
    assert [p for _, p, _ in ev] == [0, 99, 100]


def test_progress_never_goes_backwards_on_out_of_order_ends() -> None:
    ev: list[tuple[str, int, int]] = []
    run_track([seg(0, 50, " a"), seg(10, 20, " b"), seg(50, 100, " c")], 100, ev)
    pcts = [p for _, p, _ in ev]
    assert pcts == sorted(pcts)
    words = [w for _, _, w in ev]
    assert words == sorted(words) and words[-1] == 3


def test_failing_progress_callback_does_not_fail_the_transcription() -> None:
    def bad(*_a: object) -> None:
        raise RuntimeError("event bus closed")

    out = t.transcribe_track(
        FakeWhisperModel(segments_by_file={"mic.wav": [seg(0, 1, " hi")]}),
        Path("mic.wav"),
        "me",
        None,
        bad,
    )
    assert [s.text for s in out] == ["hi"]


def test_failing_progress_callback_is_logged_once(caplog: pytest.LogCaptureFixture) -> None:
    def bad(*_a: object) -> None:
        raise RuntimeError("event bus closed")

    m = FakeWhisperModel(segments_by_file={"mic.wav": [seg(0, 1, " a"), seg(1, 2, " b")]})
    t.transcribe_track(m, Path("mic.wav"), "me", None, bad)
    assert caplog.text.count("Progress callback failed") == 1


def test_failure_message_names_code_track_and_percent_but_partial_is_a_copy_of_progress() -> None:
    m = FakeWhisperModel(
        segments_by_file={"mic.wav": [seg(0, 50, " a"), seg(50, 100, " b")]}, fail_after=1
    )
    with pytest.raises(t.TranscriptionFailed) as ei:
        t.transcribe_track(m, Path("mic.wav"), "me", None)
    assert "WHISPER_OUT_OF_MEMORY on me at 50%" in str(ei.value)
    assert isinstance(ei.value.__cause__, MemoryError)
    assert [s.text for s in ei.value.partial] == ["a"]


def test_segment_text_never_reaches_the_logs_on_failure(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level("DEBUG")
    m = FakeWhisperModel(
        segments_by_file={"mic.wav": [seg(0, 50, " confidential salary"), seg(50, 100, " b")]},
        fail_after=1,
    )
    with pytest.raises(t.TranscriptionFailed):
        t.transcribe_track(m, Path("mic.wav"), "me", None)
    assert "Transcription of me track failed" in caplog.text
    assert "confidential" not in caplog.text and "salary" not in caplog.text


# ---------- out-of-memory classification with real CTranslate2 strings ----------
# Strings found in ctranslate2 4.9.1 (ctranslate2.dll): "CUDA failed with error " + the CUDA text,
# "cuBLAS failed with status " + status name, and std::bad_alloc (pybind11 raises MemoryError).


@pytest.mark.parametrize(
    "exc",
    [
        MemoryError(),
        RuntimeError("CUDA failed with error out of memory"),
        RuntimeError("CUDA failed with error Out of memory"),
    ],
)
def test_real_out_of_memory_errors_are_classified(exc: BaseException) -> None:
    assert t.is_out_of_memory(exc)


@pytest.mark.parametrize(
    "message",
    [
        "cuBLAS failed with status CUBLAS_STATUS_ALLOC_FAILED",
        "cuDNN failed with status CUDNN_STATUS_ALLOC_FAILED",
        "bad allocation",
        "Bad Allocation",
    ],
)
def test_allocation_failures_count_as_out_of_memory(message: str) -> None:
    assert t.is_out_of_memory(RuntimeError(message))


def test_unrelated_runtime_errors_are_not_out_of_memory() -> None:
    assert not t.is_out_of_memory(RuntimeError("CUDA failed with error unknown error"))
    assert not t.is_out_of_memory(OSError("disk full"))


# ---------- load_whisper ----------


def _patch_build(monkeypatch: pytest.MonkeyPatch, build: object, cuda: bool = False) -> None:
    monkeypatch.setattr("faster_whisper.WhisperModel", build)
    monkeypatch.setattr(t, "_cuda_available", lambda: cuda)


def test_concurrent_loads_of_the_same_model_build_once(monkeypatch: pytest.MonkeyPatch) -> None:
    built: list[str] = []

    def build(name: str, **_k: object) -> NS:
        built.append(name)
        return NS()

    _patch_build(monkeypatch, build)
    results: list[object] = []
    errs = run_threads([lambda: results.append(t.load_whisper("small")) for _ in range(4)])
    assert errs == [] and built == ["small"] and len({id(r) for r in results}) == 1


def test_model_ready_check_does_not_wait_for_a_running_load(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # load_whisper holds its lock during a (possibly long) load, so B12's check is model_ready().
    entered, release, other_done = threading.Event(), threading.Event(), threading.Event()

    def build(name: str, **_k: object) -> NS:
        entered.set()
        release.wait(10)
        return NS()

    _patch_build(monkeypatch, build)
    monkeypatch.setattr("faster_whisper.utils.download_model", lambda *_a, **_k: "/m")
    slow = threading.Thread(target=lambda: t.load_whisper("small"))
    fast = threading.Thread(target=lambda: (t.model_ready("base"), other_done.set()))
    try:
        slow.start()
        assert entered.wait(5)
        fast.start()
        assert other_done.wait(0.5), "model_ready waited for the slow load"
    finally:
        release.set()
        slow.join(10)
        fast.join(10)


def test_failed_load_is_not_cached_and_can_be_retried(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = {"n": 0}

    def build(*_a: object, **_k: object) -> NS:
        calls["n"] += 1
        if calls["n"] == 1:
            raise OSError("network dropped")
        return NS()

    _patch_build(monkeypatch, build)
    with pytest.raises(OSError):
        t.load_whisper("small")
    assert t.load_whisper("small") is t.load_whisper("small") and calls["n"] == 2


def test_model_ready_uses_download_model_local_only_and_never_loads(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    (tmp_path / "model.bin").write_bytes(b"x")
    seen: list[tuple[str, dict[str, object]]] = []

    def fake_download(name: str, **kw: object) -> str:
        seen.append((name, kw))
        if name == "missing":
            raise FileNotFoundError("not on disk")
        return str(tmp_path)

    monkeypatch.setattr("faster_whisper.utils.download_model", fake_download)
    monkeypatch.setattr("faster_whisper.WhisperModel", lambda *_a, **_k: pytest.fail("no load"))
    assert t.model_ready("small") and not t.model_ready("missing")
    assert seen[0] == ("small", {"cache_dir": str(t.models_dir()), "local_files_only": True})


def test_default_is_local_files_only(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[object] = []
    _patch_build(monkeypatch, lambda _n, **kw: seen.append(kw["local_files_only"]) or NS())
    t.load_whisper("small")
    t.clear_model_cache()
    t.load_whisper("small", local_files_only=False)
    assert seen == [True, False]


def test_loading_another_model_frees_the_cached_one(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_build(monkeypatch, lambda *_a, **_k: NS())
    t.load_whisper("small")
    t.load_whisper("base")
    assert list(t._whisper_cache) == [("base", "auto")]  # noqa: SLF001


def test_local_files_only_when_not_downloaded_raises_hub_error_and_caches_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from huggingface_hub.errors import LocalEntryNotFoundError

    seen: list[object] = []

    def build(name: str, **kw: object) -> NS:
        seen.append(kw["local_files_only"])
        if kw["local_files_only"]:
            raise LocalEntryNotFoundError("not in the local folder")
        return NS()

    _patch_build(monkeypatch, build)
    with pytest.raises(LocalEntryNotFoundError) as ei:
        t.load_whisper("small", local_files_only=True)
    assert isinstance(ei.value, OSError)  # B12 can catch it as OSError / FileNotFoundError
    assert (
        t.load_whisper("small", local_files_only=False) is not None
    )  # the download path still works afterwards
    assert seen == [True, False]


def test_cached_model_is_returned_whatever_local_files_only_says(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_build(monkeypatch, lambda *_a, **_k: NS())
    a = t.load_whisper("small")
    assert t.load_whisper("small", local_files_only=True) is a


@pytest.mark.parametrize(
    "exc", [ValueError("float16 not supported"), OSError("dll missing"), MemoryError()]
)
def test_cuda_load_falls_back_to_cpu_for_any_exception_type(
    monkeypatch: pytest.MonkeyPatch, exc: Exception
) -> None:
    devices: list[object] = []

    def build(_n: str, **kw: object) -> NS:
        devices.append((kw["device"], kw["compute_type"]))
        if kw["device"] == "cuda":
            raise exc
        return _ok_model()

    _patch_build(monkeypatch, build, cuda=True)
    t.load_whisper("small")
    assert devices == [("cuda", "float16"), ("cpu", "int8")]


def _ok_model() -> NS:
    return NS(transcribe=lambda *_a, **_k: ([], NS()))


def test_cuda_warm_up_failure_falls_back_to_cpu_and_never_caches_the_cuda_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    built: list[NS] = []

    def build(_n: str, **kw: object) -> NS:
        def transcribe(audio: object, **_k: object) -> tuple[list[NS], NS]:
            if kw["device"] == "cuda":
                raise RuntimeError("Library cublas64_12.dll is not found or cannot be loaded")
            return [], NS()

        m = NS(device=kw["device"], transcribe=transcribe)
        built.append(m)
        return m

    _patch_build(monkeypatch, build, cuda=True)
    model = t.load_whisper("small")
    assert [m.device for m in built] == ["cuda", "cpu"]
    assert model is built[1] and t._whisper_cache[("small", "auto")] is built[1]  # noqa: SLF001
    # the warm-up transcribes silence, as 16 kHz float32, in English, with no VAD
    seen: list[tuple[object, dict[str, object]]] = []
    ok = NS(transcribe=lambda a, **k: seen.append((a, k)) or ([], NS()))
    _patch_build(monkeypatch, lambda *_a, **_k: ok, cuda=True)
    t.clear_model_cache()
    t.load_whisper("small")
    audio, kw = seen[0]
    assert audio.dtype.name == "float32" and audio.shape == (16000,) and not audio.any()  # type: ignore[attr-defined]
    assert kw == {"language": "en", "vad_filter": False}


def test_cuda_warm_up_failure_in_the_segments_also_falls_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def gen() -> object:
        raise RuntimeError("cublas failed")
        yield  # pragma: no cover

    devices: list[object] = []

    def build(_n: str, **kw: object) -> NS:
        devices.append(kw["device"])
        return (
            NS(transcribe=lambda *_a, **_k: (gen(), NS()))
            if kw["device"] == "cuda"
            else _ok_model()
        )

    _patch_build(monkeypatch, build, cuda=True)
    t.load_whisper("small")
    assert devices == ["cuda", "cpu"]


def test_explicit_device_skips_cuda_detection(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[object] = []
    _patch_build(
        monkeypatch,
        lambda _n, **kw: seen.append((kw["device"], kw["compute_type"])) or NS(),
        cuda=True,
    )
    monkeypatch.setattr(t, "_cuda_available", lambda: pytest.fail("must not probe CUDA"))
    t.load_whisper("small", device="cpu")
    assert seen == [("cpu", "int8")]


def test_network_error_on_cuda_is_not_retried_on_cpu(monkeypatch: pytest.MonkeyPatch) -> None:
    devices: list[object] = []

    def build(_n: str, **kw: object) -> NS:
        devices.append(kw["device"])
        raise ConnectionError("offline")

    _patch_build(monkeypatch, build, cuda=True)
    with pytest.raises(ConnectionError):
        t.load_whisper("small")
    assert devices == ["cuda"]


def test_missing_local_model_is_not_retried_on_cpu(monkeypatch: pytest.MonkeyPatch) -> None:
    from huggingface_hub.errors import LocalEntryNotFoundError

    devices: list[object] = []

    def build(_n: str, **kw: object) -> NS:
        devices.append(kw["device"])
        raise LocalEntryNotFoundError("not on disk")

    _patch_build(monkeypatch, build, cuda=True)
    with pytest.raises(LocalEntryNotFoundError):
        t.load_whisper("small")
    assert devices == ["cuda"]


# ---------- wav_has_sound ----------


def _wav(
    path: Path, samples: list[int], rate: int = 16000, channels: int = 1, width: int = 2
) -> Path:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(width)
        w.setframerate(rate)
        fmt = "<h" if width == 2 else "<B"
        w.writeframes(b"".join(struct.pack(fmt, s) for s in samples))
    return path


def test_wav_threshold_boundary_and_negative_peak(tmp_path: Path) -> None:
    assert not t.wav_has_sound(_wav(tmp_path / "a.wav", [65, -65] * 100))  # 0.00198
    assert t.wav_has_sound(_wav(tmp_path / "b.wav", [0, 66] * 100))  # 0.00201
    assert t.wav_has_sound(_wav(tmp_path / "c.wav", [0, -32768, 0]))  # full-scale negative peak


def test_wav_empty_file_is_silent_and_missing_file_is_not_swallowed(tmp_path: Path) -> None:
    assert not t.wav_has_sound(_wav(tmp_path / "empty.wav", []))
    with pytest.raises(FileNotFoundError):
        t.wav_has_sound(tmp_path / "missing.wav")


def test_wav_8_bit_is_always_treated_as_sound(tmp_path: Path) -> None:
    assert t.wav_has_sound(_wav(tmp_path / "u8.wav", [128] * 100, width=1))


def test_wav_stereo_is_read_in_bounded_chunks_and_finds_late_sound(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rate = 8000
    silent = [0, 0] * (rate * 25)  # 25 s of stereo silence, then one loud frame
    p = _wav(tmp_path / "loop.wav", [*silent, 20000, 0], rate=rate, channels=2)
    asked: list[int] = []
    real = wave.Wave_read.readframes

    def spy(self: wave.Wave_read, n: int) -> bytes:
        asked.append(n)
        return real(self, n)

    monkeypatch.setattr(wave.Wave_read, "readframes", spy)
    assert t.wav_has_sound(p)
    assert len(asked) == 3 and max(asked) == rate * 10  # never the whole file at once


def test_known_limit_wav_with_zeroed_header_reads_silent(tmp_path: Path) -> None:
    # KNOWN LIMIT: B13 must call repair_wav_header() on crash files before this check.
    p = _wav(tmp_path / "crash.wav", [12000] * 16000)
    raw = bytearray(p.read_bytes())
    raw[40:44] = struct.pack("<I", 0)  # data chunk size
    p.write_bytes(raw)
    assert not t.wav_has_sound(p)
