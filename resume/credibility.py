import re
from dataclasses import dataclass, field
from datetime import date

from db.connection import get_conn
from resume.parser import ParsedResume

# Zone 4 ("considerable preparation" — bachelor's + several years) is used as the
# default baseline for a generic "senior"-type title when we can't map the resume's
# job title to a specific O*NET occupation code — see scripts/build_reference_stats.py
# for how these zone thresholds were derived from O*NET's own reference text.
DEFAULT_SENIOR_ZONE = 4

SENIOR_TITLE_KEYWORDS = ("senior", "staff", "principal", "lead", "director", "head of", "vp", "chief")
# Titles held at a university (student lead, lab lead) aren't industry seniority claims.
ACADEMIC_EMPLOYER_RE = re.compile(r"\b(university|college|school|academy|institute of technology)\b", re.IGNORECASE)

BUZZWORDS = (
    "results-driven", "team player", "synergy", "detail-oriented", "self-starter",
    "go-getter", "hard worker", "passionate", "dynamic", "proactive",
    "excellent communication skills", "think outside the box", "fast-paced environment",
    "wear many hats", "hit the ground running",
)
# Quantified results: money ($2.5M, $40k), percentages, multipliers (3x), counts
# with k/M/B suffixes (200k, 50K, 1.2M), comma-grouped numbers (10,000), and
# numbers with common engineering or business units (120 ms, 500 QPS, 3 hours).
METRIC_PATTERN = re.compile(
    r"\$\s*\d[\d,]*(?:\.\d+)?\s*[kmb]?\b"
    r"|\b\d+(?:\.\d+)?\s*(?:%|percent\b|x\b)"
    r"|\b\d+(?:\.\d+)?\s*[kmb]\b"
    r"|\b\d{1,3}(?:,\d{3})+\b"
    r"|\b\d+(?:\.\d+)?\s*(?:million|billion|thousand|ms|seconds?|minutes?|hours?|days?|weeks?|qps|rps|tps|gb|tb|"
    r"users|customers|clients|requests|transactions|engineers|interns|people|installs|downloads)\b",
    re.IGNORECASE,
)
GAP_MONTHS_THRESHOLD = 3
EDUCATION_GAP_GRACE_MONTHS = 12  # a gap ending up to a year before graduation is school


@dataclass
class ConsistencyFlag:
    kind: str
    detail: str
    severity: str  # "low", "medium", "high"


@dataclass
class ConsistencyResult:
    flags: list[ConsistencyFlag] = field(default_factory=list)
    total_experience_years: float = 0.0


def _months_between(a: date, b: date) -> int:
    return (b.year - a.year) * 12 + (b.month - a.month)


def _add_months(d: date, months: int) -> date:
    index = d.year * 12 + d.month - 1 + months
    return date(index // 12, index % 12 + 1, 1)


def _senior_min_years() -> float:
    try:
        with get_conn() as conn:
            row = conn.execute(
                "SELECT min_years_estimate FROM onet_job_zones WHERE zone = ?", (DEFAULT_SENIOR_ZONE,)
            ).fetchone()
    except Exception:
        row = None
    return row["min_years_estimate"] if row else 4.0


def _merged_months(ranges: list[tuple[date, date]]) -> int:
    """Total months covered by date ranges, counting overlapping time once."""
    total = 0
    merged_start: date | None = None
    merged_end: date | None = None
    for start, end in sorted(ranges):
        if end < start:
            continue
        if merged_start is None:
            merged_start, merged_end = start, end
        elif start <= merged_end:
            merged_end = max(merged_end, end)
        else:
            total += _months_between(merged_start, merged_end)
            merged_start, merged_end = start, end
    if merged_start is not None:
        total += _months_between(merged_start, merged_end)
    return total


def _gap_explained_by_education(gap_start: date, gap_end: date, parsed: ParsedResume) -> bool:
    for edu in parsed.education:
        if edu.start_date and edu.graduation_date:
            if edu.start_date <= gap_end and edu.graduation_date >= gap_start:
                return True
        elif edu.graduation_date:
            if gap_start <= edu.graduation_date <= _add_months(gap_end, EDUCATION_GAP_GRACE_MONTHS):
                return True
    return False


def _claim_supported(claim: str, evidence: str, evidence_skills: set[int] | None, candidates) -> bool:
    from resume.taxonomy import normalize_skill, term_in_text

    if term_in_text(claim.lower(), evidence):
        return True
    if candidates is None or evidence_skills is None:
        return False
    skill_id = normalize_skill(claim, candidates=candidates)
    return skill_id is not None and skill_id in evidence_skills


def check_internal_consistency(
    parsed: ParsedResume, today: date | None = None, candidates: list[tuple[str, int]] | None = None
) -> ConsistencyResult:
    """Pure Python/date-math checks — no LLM call. Flags timeline inconsistencies,
    seniority-vs-experience mismatches, buzzword-heavy/metric-light writing, and skill
    claims with no supporting evidence anywhere in the resume's own bullets or projects.

    `candidates` (taxonomy terms) lets skill claims count as supported through
    aliases ("Postgres" for "PostgreSQL"); without it only the literal word counts."""
    today = today or date.today()
    flags: list[ConsistencyFlag] = []

    dated = [e for e in parsed.experience if e.start_date is not None]
    for e in dated:
        if e.end_date and e.end_date < e.start_date:
            flags.append(ConsistencyFlag(
                "invalid_dates", f'"{e.title}" at {e.company} ends before it starts', "medium"))
        elif e.start_date > today:
            flags.append(ConsistencyFlag(
                "future_dates", f'"{e.title}" at {e.company} starts in the future', "low"))
    entries = sorted(
        (e for e in dated if not (e.end_date and e.end_date < e.start_date)), key=lambda e: e.start_date
    )

    # Walk roles in start order, tracking how far covered time reaches so far. A
    # role nested inside a longer one is neither a gap nor a new overlap pair.
    covered_until: date | None = None
    covering = None
    for entry in entries:
        entry_end = entry.end_date or today
        if covered_until is not None:
            if entry.start_date < covered_until:
                flags.append(ConsistencyFlag(
                    "timeline_overlap",
                    f'"{covering.title}" at {covering.company} overlaps with "{entry.title}" at {entry.company} '
                    f"by ~{_months_between(entry.start_date, min(covered_until, entry_end))} month(s)",
                    "medium",
                ))
            else:
                gap_months = _months_between(covered_until, entry.start_date)
                if gap_months > GAP_MONTHS_THRESHOLD and not _gap_explained_by_education(
                    covered_until, entry.start_date, parsed
                ):
                    flags.append(ConsistencyFlag(
                        "timeline_gap",
                        f'{gap_months}-month gap between "{covering.title}" at {covering.company} and '
                        f'"{entry.title}" at {entry.company}',
                        "low",
                    ))
        if covered_until is None or entry_end > covered_until:
            covered_until, covering = entry_end, entry

    total_years = round(_merged_months([(e.start_date, e.end_date or today) for e in entries]) / 12, 1)

    senior_min_years = _senior_min_years()
    for i, entry in enumerate(entries):
        if ACADEMIC_EMPLOYER_RE.search(entry.company or ""):
            continue
        title_lower = entry.title.lower()
        is_senior_title = False
        for kw in SENIOR_TITLE_KEYWORDS:
            if not re.search(rf"\b{re.escape(kw)}\b", title_lower):
                continue
            if kw == "lead" and "lead generation" in title_lower:
                continue  # "lead generation" is a sales/marketing term, not a seniority signal
            is_senior_title = True
            break
        if not is_senior_title:
            continue
        # Experience before this role, with concurrent earlier roles counted once.
        prior_ranges = [
            (p.start_date, min(p.end_date or entry.start_date, entry.start_date)) for p in entries[:i]
        ]
        prior_years = _merged_months(prior_ranges) / 12
        if prior_years < senior_min_years:
            flags.append(ConsistencyFlag(
                "seniority_mismatch",
                f'"{entry.title}" at {entry.company} claimed after only ~{prior_years:.1f} year(s) of '
                f"prior experience (O*NET Job Zone {DEFAULT_SENIOR_ZONE} baseline expects ~{senior_min_years:.0f}+)",
                "medium",
            ))

    all_bullets = [b for e in parsed.experience for b in e.bullets]
    project_bullets = [b for p in parsed.projects for b in p.bullets]
    if len(all_bullets) >= 3:
        buzzword_hits = sum(1 for b in all_bullets if any(bw in b.lower() for bw in BUZZWORDS))
        metric_hits = sum(1 for b in all_bullets if METRIC_PATTERN.search(b))
        if buzzword_hits >= 2 and buzzword_hits / len(all_bullets) > metric_hits / len(all_bullets):
            flags.append(ConsistencyFlag(
                "buzzword_heavy",
                f"{buzzword_hits}/{len(all_bullets)} bullets are buzzword-style vs only "
                f"{metric_hits}/{len(all_bullets)} with quantified metrics",
                "low",
            ))

    evidence_parts = all_bullets + project_bullets + [p.name for p in parsed.projects]
    evidence_parts += [e.title for e in parsed.experience]
    evidence = "\n".join(evidence_parts)
    evidence_skills = None
    if candidates is not None:
        from resume.taxonomy import find_all_skills

        evidence_skills = find_all_skills(evidence, candidates=candidates)
    unsupported = [
        s for s in parsed.skills_claimed if not _claim_supported(s, evidence, evidence_skills, candidates)
    ]
    if unsupported:
        flags.append(ConsistencyFlag(
            "unsupported_skill_claims",
            f'{len(unsupported)} claimed skill(s) have no supporting mention in any bullet or project: '
            f'{", ".join(unsupported[:10])}',
            "low",
        ))

    return ConsistencyResult(flags=flags, total_experience_years=total_years)
