"""What a set of postings asks for, in its own words, compared with one resume.

Local only: no API calls. Built for the archived postings you won't apply to, which
are still a good sample of how recruiters describe the roles you want.

Counts are per company, not per posting, so one company's template text (ten near
identical postings) can't crowd out what the market as a whole says."""

import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from ingestion.base import strip_html
from matching.experience import years_asked
from resume.taxonomy import find_all_skills

MIN_COMPANIES = 2
TOP_PHRASES = 60

_TOKEN_RE = re.compile(r"[a-z][a-z0-9+#]*(?:[./-][a-z0-9+#]+)*")
_POSSESSIVE_RE = re.compile(r"(\w)['’]s\b")
_APOSTROPHE_RE = re.compile(r"['’]")

# Words that can't start or end a useful phrase.
_STOPWORDS = frozenset(
    """
    a about above across after again against all also am an and any are as at be because been before being
    below between both but by can could did do does doing down during each either etc few for from further
    had has have having he her here hers him his how i if in into is it its itself just least less like
    may me might more most much must my no nor not now of off on once only or other our ours out over own
    per same she should so some such than that the their theirs them then there these they this those
    through to too under until up upon us very via was we well were what when where which while who whom
    why will with within without would you your yours
    able ability across including new etc e.g i.e plus strong excellent good great preferred required
    requirements responsibilities qualifications role team teams work working company years year
    experience experiences job position candidate candidates ideal looking join help make
    dont doesnt isnt arent youll youre youve weve theyre wont cant lets whats thats theres every day
    """.split()
)

# Phrases with any of these words are hiring boilerplate (equal opportunity,
# benefits, pay, places), not skills or recruiter language to mirror.
_BOILERPLATE = frozenset(
    """
    gender identity orientation sexual veteran veterans disability disabilities race religion color
    national origin marital pregnancy ancestry genetic citizenship protected equal opportunity employer
    accommodation accommodations privacy notice policy applicants applicant benefits insurance dental
    medical vision 401k 401 pto parental leave vacation holidays salary compensation equity pay range base
    bonus stipend wellness san francisco york seattle london angeles boston austin office offices hybrid
    onsite relocation visa sponsorship eeo affirmative background check
    """.split()
)

# Section headings and other format signals, by the words postings use for them.
SECTION_PATTERNS: dict[str, re.Pattern] = {
    name: re.compile(pattern, re.IGNORECASE)
    for name, pattern in {
        "About the company": r"\babout us\b|\bwho we are\b|\bour mission\b|\babout the company\b",
        "About the role": r"\babout (?:the|this) (?:role|position|team|job|opportunity)\b|\brole overview\b|\bthe opportunity\b",
        "What you'll do": r"\bresponsibilities\b|\bwhat you(?:'|’)?ll do\b|\bwhat you will do\b|\bin this role\b|\byou will\b",
        "What we're looking for": (
            r"\b(?:minimum|basic|required) qualifications\b|\bwhat we(?:'|’)?re looking for\b|\bwho you are\b"
            r"|\babout you\b|\byou (?:have|bring|might be)\b|\bqualifications\b|\brequirements\b"
        ),
        "Nice to have": r"\bnice[- ]to[- ]haves?\b|\bpreferred qualifications\b|\bbonus (?:points|if)\b|\bextra credit\b",
        "Tech stack listed": r"\btech(?:nology)? stack\b|\bour stack\b|\btools we use\b",
        "Pay range given": r"\$\s?\d{2,3}(?:,\d{3}|k)",
        "Interview process described": r"\binterview(?:ing)? process\b|\bhiring process\b",
        "Mentions visa sponsorship": r"\bsponsor(?:ship)?\b|\bvisa\b",
        "Mentions a degree": r"\bbachelor|\bmaster(?:'|’)?s\b|\bph\.?d\b|\bdegree\b",
        "Mentions remote or hybrid": r"\bremote\b|\bhybrid\b",
    }.items()
}

# Action verbs postings use for the work, and their common forms. Mirroring the
# posting's verbs in resume bullets helps both keyword filters and human readers.
ACTION_VERBS: dict[str, re.Pattern] = {
    verb: re.compile(rf"\b(?:{forms})\b", re.IGNORECASE)
    for verb, forms in {
        "build": "build|builds|building|built",
        "design": "design|designs|designing|designed",
        "develop": "develop|develops|developing|developed",
        "ship": "ship|ships|shipping|shipped",
        "deploy": "deploy|deploys|deploying|deployed",
        "own": "own|owns|owning|owned|ownership",
        "lead": "lead|leads|leading|led",
        "scale": "scale|scales|scaling|scaled",
        "optimize": "optimize|optimizes|optimizing|optimized|optimise|optimised",
        "evaluate": "evaluate|evaluates|evaluating|evaluated|evaluation|evals?",
        "integrate": "integrate|integrates|integrating|integrated|integration",
        "architect": "architect|architects|architecting|architected",
        "prototype": "prototype|prototypes|prototyping|prototyped",
        "automate": "automate|automates|automating|automated|automation",
        "debug": "debug|debugs|debugging|debugged",
        "monitor": "monitor|monitors|monitoring|monitored",
        "collaborate": "collaborate|collaborates|collaborating|collaborated|collaboration",
        "mentor": "mentor|mentors|mentoring|mentored",
        "fine-tune": "fine-tune|fine-tunes|fine-tuning|fine-tuned|finetune|finetuning",
        "research": "research|researches|researching|researched",
    }.items()
}


@dataclass
class Posting:
    job_id: int
    company: str
    title: str
    text: str


@dataclass
class TermCount:
    term: str
    companies: int
    postings: int
    in_resume: bool


@dataclass
class CorpusReport:
    postings: int
    companies: int
    skills: list[TermCount] = field(default_factory=list)
    phrases: list[TermCount] = field(default_factory=list)
    verbs: list[TermCount] = field(default_factory=list)
    sections: list[tuple[str, int]] = field(default_factory=list)  # (signal, postings with it)
    years: Counter = field(default_factory=Counter)  # years asked -> postings; None = not stated


def tokens(text: str) -> list[str]:
    """Lowercase words. "bachelor's" becomes "bachelor" and "don't" becomes "dont"
    (a stopword), so apostrophes don't split words into fragments."""
    text = _POSSESSIVE_RE.sub(r"\1", (text or "").lower())
    return _TOKEN_RE.findall(_APOSTROPHE_RE.sub("", text))


def _singular(word: str) -> str:
    return word[:-1] if len(word) > 3 and word.endswith("s") and not word.endswith("ss") else word


def phrases_in(text: str, sizes: tuple[int, ...] = (2, 3)) -> set[str]:
    """Distinct 2- and 3-word phrases that start and end on a content word and
    contain no boilerplate word."""
    words = tokens(text)
    found = set()
    for n in sizes:
        for i in range(len(words) - n + 1):
            gram = words[i : i + n]
            if gram[0] in _STOPWORDS or gram[-1] in _STOPWORDS:
                continue
            if any(w in _BOILERPLATE for w in gram) or any(w.isdigit() for w in gram):
                continue
            found.add(" ".join(gram))
    return found


def _padded(text: str) -> str:
    """Text for whole-phrase lookups, with plurals folded ("AI agents" finds "AI agent")."""
    return f" {' '.join(_singular(w) for w in tokens(text))} "


def _by_company(postings: list[Posting], terms_per_posting: list[set]) -> tuple[Counter, Counter]:
    companies_with: dict[str, set[str]] = defaultdict(set)
    postings_with: Counter = Counter()
    for posting, terms in zip(postings, terms_per_posting):
        for term in terms:
            companies_with[term].add(posting.company.lower())
            postings_with[term] += 1
    return Counter({term: len(cos) for term, cos in companies_with.items()}), postings_with


def _drop_contained(ranked: list[tuple[str, int]]) -> list[tuple[str, int]]:
    """Keep "machine learning models" or "machine learning", not both, when the
    longer phrase is in exactly as many companies (it says the same thing)."""
    counts = dict(ranked)
    kept = []
    for phrase, count in ranked:
        padded = f" {phrase} "
        if any(other != phrase and padded in f" {other} " and counts[other] == count for other in counts):
            continue
        kept.append((phrase, count))
    return kept


def build_report(
    postings: list[Posting],
    resume_text: str,
    candidates: list[tuple[str, int]],
    skill_names: dict[int, str],
    min_companies: int = MIN_COMPANIES,
    top_phrases: int = TOP_PHRASES,
) -> CorpusReport:
    # Some stored postings still hold HTML from before strip_html was fixed.
    postings = [Posting(p.job_id, p.company, p.title, strip_html(p.text)) for p in postings]
    resume_padded = _padded(resume_text)
    resume_skills = find_all_skills(resume_text, candidates) if resume_text else set()
    report = CorpusReport(postings=len(postings), companies=len({p.company.lower() for p in postings}))

    skill_sets = [find_all_skills(p.text, candidates) for p in postings]
    skill_companies, skill_postings = _by_company(postings, skill_sets)
    report.skills = [
        TermCount(skill_names.get(sid, str(sid)), n, skill_postings[sid], sid in resume_skills)
        for sid, n in skill_companies.most_common()
        if n >= min_companies
    ]

    phrase_companies, phrase_postings = _by_company(postings, [phrases_in(p.text) for p in postings])
    ranked = [(ph, n) for ph, n in phrase_companies.most_common() if n >= min_companies][: top_phrases * 3]
    report.phrases = [
        TermCount(ph, n, phrase_postings[ph], _padded(ph) in resume_padded)
        for ph, n in _drop_contained(ranked)[:top_phrases]
    ]

    verb_sets = [{v for v, rx in ACTION_VERBS.items() if rx.search(p.text)} for p in postings]
    verb_companies, verb_postings = _by_company(postings, verb_sets)
    report.verbs = [
        TermCount(v, n, verb_postings[v], bool(ACTION_VERBS[v].search(resume_text or "")))
        for v, n in verb_companies.most_common()
    ]

    report.sections = sorted(
        ((name, sum(1 for p in postings if rx.search(p.text))) for name, rx in SECTION_PATTERNS.items()),
        key=lambda item: -item[1],
    )
    report.years = Counter(years_asked(p.text) for p in postings)
    return report
