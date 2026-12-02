"""Listicle compilations: several moments stitched into one vertical clip under a theme.

Pure: moments, transcript words and loudness in; compilation plans out. Themes (owner decision
2026-12-02, ADR-0045), each made only when the video supports it (``min_parts`` or more):

- ``top``: the best moments, counting down from #N to #1.
- ``rage``: moments where the streamer loses their temper. Uses the judge's ``rage`` score when
  the moment was judged, else angry words in the transcript plus loud audio.
- ``deaths``: every in-game death, in order. Found from spoken cues anywhere in the video
  ("I died", "he killed me", "wasted"); a judged moment that the judge scored as no death
  vetoes a cue inside it (e.g. "I'm dead" meaning laughing).

The output video is capped at ``max_total_s``; each part is at most ``part_s`` long.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from clipforge.ports.pipeline import Word

THEMES = ("top", "rage", "deaths")

_RAGE_WORDS = re.compile(
    r"\b(f+u+c+k+\w*|shit\w*|damn\w*|wtf|bs|stupid|trash|garbage|idiot\w*|hate|bruh+|"
    r"are you (kidding|serious)|what the|come on|why+|no+)\b",
    re.I,
)
_DEATH_CUES = re.compile(
    r"\b((i|we)('m| am| are|'re)? (just )?(died|dead|dying)|"
    r"(i|we) (just )?(got|get) (killed|shot|wasted|eliminated|knocked)|"
    r"(killed|shot|sniped|murdered|one-shot|clapped|knocked) (me|us)|"
    r"wasted|you died|game over|respawn\w*)\b",
    re.I,
)


@dataclass(frozen=True, slots=True)
class Moment:
    start_s: float
    end_s: float
    score: float
    peak_s: float | None = None
    judge_scores: Mapping[str, float] | None = None  # None: not judged
    audio: float = 0.0  # the moment's loudness component, 0..1


@dataclass(frozen=True, slots=True)
class Part:
    start_s: float
    end_s: float
    label: str  # shown on screen, e.g. "#3"


@dataclass(frozen=True, slots=True)
class Compilation:
    theme: str
    title: str
    parts: tuple[Part, ...]
    score: float  # mean score of the moments used: ranks it among the single moments

    @property
    def duration_s(self) -> float:
        return sum(p.end_s - p.start_s for p in self.parts)


@dataclass(frozen=True)
class CompilationConfig:
    min_parts: int = 3
    max_parts: int = 5
    part_s: float = 12.0
    max_total_s: float = 60.0
    rage_min: float = 0.6
    death_min: float = 0.5  # judge score under which a cue inside a judged moment is vetoed
    death_before_s: float = 8.0  # a death part shows the run-up...
    death_after_s: float = 3.0  # ...and the reaction
    death_merge_s: float = 11.0  # cues closer than this are one death (parts never overlap)
    themes: tuple[str, ...] = field(default=THEMES)


def _part(m: Moment, part_s: float) -> tuple[float, float]:
    """At most part_s of the moment, around its peak (a bit more lead-in than tail)."""
    if m.end_s - m.start_s <= part_s:
        return m.start_s, m.end_s
    centre = m.peak_s if m.peak_s is not None else (m.start_s + m.end_s) / 2
    a = min(max(m.start_s, centre - part_s * 0.6), m.end_s - part_s)
    return round(a, 3), round(a + part_s, 3)


def _fit(n_max: int, part_len: float, cfg: CompilationConfig) -> int:
    return max(0, min(n_max, cfg.max_parts, int(cfg.max_total_s // max(part_len, 0.1))))


def _countdown(
    theme: str, title: str, picks: Sequence[Moment], cfg: CompilationConfig
) -> Compilation:
    """Best last: picks are best-first; parts play #N ... #1."""
    spans = [_part(m, cfg.part_s) for m in picks]
    parts = tuple(Part(a, b, f"#{len(picks) - i}") for i, (a, b) in enumerate(reversed(spans)))
    score = sum(m.score for m in picks) / len(picks)
    return Compilation(theme, title, parts, round(score, 4))


def _words_in(words: Sequence[Word], a: float, b: float) -> str:
    return " ".join(w.text for w in words if w.start >= a and w.end <= b)


def rage_score(m: Moment, words: Sequence[Word]) -> float:
    if m.judge_scores is not None and "rage" in m.judge_scores:
        return float(m.judge_scores["rage"])
    hits = len(_RAGE_WORDS.findall(_words_in(words, m.start_s, m.end_s)))
    if hits < 2:
        return 0.0
    return min(1.0, 0.4 + 0.15 * hits) * min(1.0, 0.3 + m.audio)


def death_times(
    words: Sequence[Word], moments: Sequence[Moment], cfg: CompilationConfig
) -> list[float]:
    """Times of spoken death cues, merged, minus cues the judge vetoed."""
    text, starts, pos = [], [], 0
    for w in words:
        starts.append((pos, w.start))
        text.append(w.text)
        pos += len(w.text) + 1
    joined = " ".join(text)
    hits: list[float] = []
    for match in _DEATH_CUES.finditer(joined):
        t = next((s for p, s in reversed(starts) if p <= match.start()), 0.0)
        hits.append(t)
    for m in moments:  # the judge's death score is the better signal where it exists
        if m.judge_scores is not None and m.judge_scores.get("death", 0.0) >= 0.8:
            hits.append(m.peak_s if m.peak_s is not None else (m.start_s + m.end_s) / 2)

    def vetoed(t: float) -> bool:
        return any(
            m.start_s <= t <= m.end_s
            and m.judge_scores is not None
            and m.judge_scores.get("death", 1.0) < cfg.death_min
            for m in moments
        )

    merged: list[float] = []
    for t in sorted(h for h in hits if not vetoed(h)):
        if not merged or t - merged[-1] > cfg.death_merge_s:
            merged.append(t)
    return merged


def build_compilations(
    moments: Sequence[Moment],
    words: Sequence[Word],
    duration_s: float,
    cfg: CompilationConfig | None = None,
) -> list[Compilation]:
    cfg = cfg or CompilationConfig()
    out: list[Compilation] = []
    best = sorted(moments, key=lambda m: -m.score)

    if "top" in cfg.themes:
        n = _fit(len(best), cfg.part_s, cfg)
        if n >= cfg.min_parts:
            out.append(_countdown("top", f"Top {n} moments", best[:n], cfg))

    if "rage" in cfg.themes:
        scored = sorted(((rage_score(m, words), m) for m in moments), key=lambda x: -x[0])
        angry = [m for s, m in scored if s >= cfg.rage_min]
        n = _fit(len(angry), cfg.part_s, cfg)
        if n >= cfg.min_parts:
            out.append(_countdown("rage", f"Top {n} rage moments", angry[:n], cfg))

    if "deaths" in cfg.themes:
        times = death_times(words, moments, cfg)
        part_len = cfg.death_before_s + cfg.death_after_s
        n = _fit(len(times), part_len, cfg)
        if n >= cfg.min_parts:
            if n < len(times):  # too many to show all: keep the ones in the best moments

                def weight(t: float) -> float:
                    return max((m.score for m in moments if m.start_s <= t <= m.end_s), default=0)

                times = sorted(sorted(times, key=lambda t: -weight(t))[:n])
                title = f"{n} deaths in one video"
            else:
                title = f"Every death ({n})"
            parts = tuple(
                Part(
                    round(max(0.0, t - cfg.death_before_s), 3),
                    round(min(duration_s, t + cfg.death_after_s), 3),
                    f"Death {i}",
                )
                for i, t in enumerate(times, start=1)
            )
            score = sum(
                max((m.score for m in moments if m.start_s <= t <= m.end_s), default=0.0)
                for t in times
            ) / len(times)
            out.append(Compilation("deaths", title, parts, round(score, 4)))
    return out
