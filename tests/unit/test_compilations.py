"""Listicle compilation planning (pure)."""

from __future__ import annotations

from clipforge.ports.pipeline import Word
from clipforge.scoring.compilations import (
    CompilationConfig,
    Moment,
    build_compilations,
    death_times,
    rage_score,
)


def words_at(*items: tuple[float, str]) -> list[Word]:
    out = []
    for t, phrase in items:
        for i, w in enumerate(phrase.split()):
            out.append(Word(w, t + i * 0.3, t + i * 0.3 + 0.25, 0.9))
    return out


def m(start: float, score: float, length: float = 30, **kw: object) -> Moment:
    return Moment(start, start + length, score, **kw)  # type: ignore[arg-type]


def by_theme(comps: list) -> dict:
    return {c.theme: c for c in comps}


def test_top_counts_down_to_the_best_and_respects_the_length_cap() -> None:
    moments = [
        m(i * 100, s, peak_s=i * 100 + 20) for i, s in enumerate([0.5, 0.9, 0.7, 0.3, 0.8, 0.6])
    ]
    top = by_theme(build_compilations(moments, [], 700))["top"]
    assert top.title == "Top 5 moments"
    assert [p.label for p in top.parts] == ["#5", "#4", "#3", "#2", "#1"]
    assert top.parts[-1].start_s >= 100 and top.parts[-1].end_s <= 130  # #1 is the 0.9 moment
    assert all(p.end_s - p.start_s <= 12.0 for p in top.parts)
    assert top.duration_s <= 60.0


def test_no_compilation_when_the_video_has_too_few_moments() -> None:
    assert build_compilations([m(0, 0.9), m(100, 0.8)], [], 200) == []


def test_rage_uses_the_judge_score_when_judged() -> None:
    calm = m(0, 0.9, judge_scores={"rage": 0.1})
    angry = [m(100 * i, 0.5, judge_scores={"rage": 0.8 + i / 100}) for i in range(1, 4)]
    rage = by_theme(build_compilations([calm, *angry], [], 500))["rage"]
    assert rage.title == "Top 3 rage moments" and len(rage.parts) == 3
    assert all(p.start_s >= 100 for p in rage.parts)  # the calm moment is left out


def test_rage_falls_back_to_angry_words_and_loudness() -> None:
    words = words_at((5, "what the hell no no why is this trash"))
    loud = m(0, 0.5, audio=0.9)
    assert rage_score(loud, words) >= 0.6
    assert rage_score(m(0, 0.5, audio=0.9), words_at((5, "nice shot everyone"))) == 0.0


def test_every_death_is_found_from_speech_and_kept_in_order() -> None:
    words = words_at(
        (50, "oh I died again"), (52, "I'm dead"), (200, "he killed me"), (400, "wasted")
    )
    times = death_times(words, [], CompilationConfig())
    assert times == [50.3, 200.3, 400.0]  # timed at "I"; 50 and 52 are one death
    deaths = by_theme(build_compilations([], words, 600))["deaths"]
    assert deaths.title == "Every death (3)"
    assert [p.label for p in deaths.parts] == ["Death 1", "Death 2", "Death 3"]
    assert deaths.parts[0].start_s == 42.3 and deaths.parts[0].end_s == 53.3


def test_judge_vetoes_a_death_cue_that_was_laughter() -> None:
    words = words_at(
        (10, "I'm dead that is so funny"), (200, "I died"), (300, "I died"), (400, "I died")
    )
    laughing = m(0, 0.8, judge_scores={"death": 0.0, "funny": 0.9})
    times = death_times(words, [laughing], CompilationConfig())
    assert times == [200.0, 300.0, 400.0]


def test_too_many_deaths_keeps_the_ones_in_the_best_moments() -> None:
    cues = [(t, "I died") for t in range(0, 1000, 100)]  # 10 deaths, only 5 fit in 60 s
    moments = [m(300, 0.9, length=10), m(700, 0.8, length=10)]
    deaths = by_theme(build_compilations(moments, words_at(*cues), 1000))["deaths"]
    assert deaths.title == "5 deaths in one video" and len(deaths.parts) == 5
    starts = [p.start_s + 8 for p in deaths.parts]
    assert 300 in starts and 700 in starts and starts == sorted(starts)
