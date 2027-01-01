// The logic of ../matching/eligibility.py. The patterns and tables come from it through
// scripts/export_eligibility.py, and the tests compare every answer with Python's.
import { RULES } from "./rules.generated.ts";

const WORD = "[\\p{L}\\p{N}_]";
const BOUNDARY = `(?:(?<=${WORD})(?!${WORD})|(?<!${WORD})(?=${WORD}))`;

/** Python's \b and \w know accented letters; JavaScript's don't, so spell them out. */
function toJs(rule: { source: string; ignoreCase: boolean }, extraFlags = ""): RegExp {
  let out = "";
  let inClass = false;
  for (let i = 0; i < rule.source.length; i++) {
    const char = rule.source[i]!;
    if (char === "\\") {
      const next = rule.source[++i]!;
      if (next === "b" && !inClass) out += BOUNDARY;
      else if (next === "w") out += inClass ? "\\p{L}\\p{N}_" : WORD;
      else if (next === "W" && !inClass) out += `[^\\p{L}\\p{N}_]`;
      else out += `\\${next}`;
      continue;
    }
    if (char === "[" && !inClass) inClass = true;
    else if (char === "]") inClass = false;
    out += char;
  }
  return new RegExp(out, `u${rule.ignoreCase ? "i" : ""}${extraFlags}`);
}

const P = RULES.patterns;
const CITIZENSHIP = toJs(P.CITIZENSHIP);
const PERMANENT_RESIDENT = toJs(P.PERMANENT_RESIDENT);
const CLEARANCE = toJs(P.CLEARANCE);
const CAN_OBTAIN = toJs(P.CAN_OBTAIN);
const NOT_NEEDED = toJs(P.NOT_NEEDED);
const OPTIONAL = toJs(P.OPTIONAL);
const EQUAL_OPPORTUNITY = toJs(P.EQUAL_OPPORTUNITY);
const OTHER_SPONSOR = toJs(P.OTHER_SPONSOR, "g");
const NO_SPONSORSHIP = toJs(P.NO_SPONSORSHIP);
const HEDGED = toJs(P.HEDGED);
const SPONSORSHIP_OFFERED = toJs(P.SPONSORSHIP_OFFERED);
const VISA_CONTEXT = toJs(P.VISA_CONTEXT);
const SENTENCE_SPLIT = toJs(P.SENTENCE_SPLIT);
const ONSITE = toJs(P.ONSITE);
const START_BY = toJs(P.START_BY);
const US_STATE_CODE = toJs(P.US_STATE_CODE, "g");
const US_PLACE = toJs(P.US_PLACE);
const FOREIGN = Object.entries(RULES.foreign).map(([name, rule]) => [name, toJs(rule)] as const);
const CODE_COUNTRIES: Record<string, string> = RULES.codeCountries;
const REGION_COUNTRIES: Record<string, string[]> = RULES.regionCountries;
const COUNTRY_ALIASES: Record<string, string> = RULES.countryAliases;

export interface Profile {
  us_citizen?: boolean | undefined;
  has_clearance?: boolean | undefined;
  needs_sponsorship?: boolean | undefined;
  onsite_ok?: boolean | undefined;
  work_countries?: string[] | undefined;
}

export type Status = "blocker" | "warning" | "unknown" | "ok";
export interface Check {
  kind: string;
  status: Status;
  message: string;
}
export interface Gate {
  kind: string;
  evidence: string;
  deadline?: string; // YYYY-MM-DD
  places?: string[];
}

const squash = (text: string) => text.split(/\s+/).filter(Boolean).join(" ");

const ENTITIES: Record<string, string> = {
  amp: "&", lt: "<", gt: ">", quot: '"', apos: "'", nbsp: "\u00a0", lsquo: "‘", rsquo: "’", ldquo: "“", rdquo: "”",
  ndash: "–", mdash: "—", hellip: "…", bull: "•", middot: "·", eacute: "é", pound: "£", euro: "€", reg: "®", trade: "™",
};
function decodeEntities(text: string): string {
  return text.replace(/&(?:#(\d{1,7})|#x([\da-f]{1,6})|(\w+));/gi, (all, dec, hex, name) => {
    if (name) return ENTITIES[name.toLowerCase()] ?? all;
    const code = parseInt(dec ?? hex, dec ? 10 : 16);
    return code > 0 && code <= 0x10ffff ? String.fromCodePoint(code) : all;
  });
}

/** strip_html() in ingestion/base.py. The bank is already plain text; this only matters for a stray "<". */
export function stripHtml(text: string): string {
  for (let i = 0; i < 3; i++) text = decodeEntities(text);
  text = text.replace(/<(script|style)\b[^>]*>[\s\S]*?<\/\1\s*>/gi, " ");
  text = text.replace(/<\s*(br|\/p|\/div|\/li|\/h[1-6]|\/tr|\/ul|\/ol|\/section)\b[^>]*>/gi, "\n");
  text = text.replace(/<\/?[a-zA-Z][^>]*>|<!--[\s\S]*?-->|<![a-zA-Z][^>]*>/g, " ");
  text = decodeEntities(text).replace(/[ \t\r\f\v\u00a0]+/g, " ");
  text = text.split("\n").map((line) => line.trim()).join("\n");
  return text.replace(/\n\s*\n+/g, "\n\n").trim();
}

function sentences(text: string): string[] {
  const normalized = text
    .replace(/[’‘]/g, "'")
    .replace(new RegExp(`${BOUNDARY}U\\.\\s?S\\.(?:\\s?A\\.)?|${BOUNDARY}USA${BOUNDARY}`, "gu"), "US");
  return normalized.split(SENTENCE_SPLIT).filter(Boolean);
}

type Detector = (sentence: string) => RegExpExecArray | null;

const requiresCitizenship: Detector = (s) =>
  NOT_NEEDED.test(s) || OPTIONAL.test(s) || EQUAL_OPPORTUNITY.test(s) ? null : CITIZENSHIP.exec(s);

const requiresClearance: Detector = (s) =>
  (NOT_NEEDED.test(s) && !CAN_OBTAIN.test(s)) || OPTIONAL.test(s) ? null : CLEARANCE.exec(s);

const refusesSponsorship: Detector = (s) => NO_SPONSORSHIP.exec(s.replace(OTHER_SPONSOR, " "));

const offersSponsorship: Detector = (s) => {
  const sentence = s.replace(OTHER_SPONSOR, " ");
  return refusesSponsorship(sentence) || !VISA_CONTEXT.test(sentence) ? null : SPONSORSHIP_OFFERED.exec(sentence);
};

const DETECTORS: [string, Detector][] = [
  ["citizenship", requiresCitizenship],
  ["clearance", requiresClearance],
  ["no_sponsorship", refusesSponsorship],
  ["sponsorship_offered", offersSponsorship],
];

/** The match with some text around it. Counts whole characters like Python does, so an
 *  emoji is one, not two, and is never cut in half. */
function excerpt(match: RegExpExecArray, text: string, after: number): string {
  const before = [...text.slice(0, match.index)];
  const end = match.index + match[0].length;
  const rest = [...text.slice(end, end + after * 2)].slice(0, after);
  return (before.length > 20 ? "…" : "") + squash(before.slice(-20).join("") + match[0] + rest.join(""));
}

function evidence(match: RegExpExecArray, text: string, width = 70): string {
  const quote = excerpt(match, text, width);
  return [...quote].slice(0, width + 60 + (quote.startsWith("…") ? 1 : 0)).join("");
}

function sentenceEvidence(match: RegExpExecArray, sentence: string): string {
  return [...sentence].length <= 200 ? squash(sentence) : excerpt(match, sentence, 40);
}

export function countryKey(name: string): string {
  const key = squash(name.toLowerCase().replaceAll(".", ""));
  return COUNTRY_ALIASES[key] ?? key;
}

/** [looks like the U.S., foreign countries or regions named] */
export function jobCountries(location: string | null): [boolean, string[]] {
  const place = location ?? "";
  const foreign = FOREIGN.filter(([, pattern]) => pattern.test(place)).map(([name]) => name);
  const us =
    US_PLACE.test(place) ||
    [...place.matchAll(US_STATE_CODE)].some((m) => !foreign.includes(CODE_COUNTRIES[m[1]!] ?? ""));
  return [us, foreign];
}

function startDeadline(match: RegExpExecArray): string | null {
  const { month, day, year } = match.groups as { month: string; day: string; year: string };
  const index = RULES.months.findIndex((m) => m.slice(0, 3) === month.toLowerCase().slice(0, 3));
  const value = new Date(Date.UTC(Number(year), index, Number(day)));
  return value.getUTCMonth() === index && value.getUTCDate() === Number(day) ? value.toISOString().slice(0, 10) : null;
}

export function detectGates(rawText: string, location: string | null, remote: boolean): Gate[] {
  const text = rawText.includes("<") ? stripHtml(rawText) : rawText;
  const found = new Map<string, string>();
  for (const sentence of sentences(text)) {
    for (const [detectedKind, detect] of DETECTORS) {
      if (found.has(detectedKind)) continue;
      const match = detect(sentence);
      if (!match) continue;
      const kind = detectedKind === "no_sponsorship" && HEDGED.test(sentence) ? "sponsorship_mixed" : detectedKind;
      if (!found.has(kind)) found.set(kind, sentenceEvidence(match, sentence));
    }
  }
  if (found.has("no_sponsorship") && found.has("sponsorship_offered")) {
    const both = `${found.get("sponsorship_offered")} / ${found.get("no_sponsorship")}`;
    found.delete("sponsorship_offered");
    found.delete("no_sponsorship");
    found.set("sponsorship_mixed", both);
  } else if (found.has("sponsorship_mixed")) {
    if (found.has("no_sponsorship")) found.delete("sponsorship_mixed");
    found.delete("sponsorship_offered");
  }
  const gates: Gate[] = [...found].map(([kind, quote]) => ({ kind, evidence: quote }));

  const onsite = ONSITE.exec(text);
  if (onsite && !remote && !/remote/i.test(location ?? "")) gates.push({ kind: "onsite", evidence: evidence(onsite, text) });

  const start = START_BY.exec(text);
  const deadline = start && startDeadline(start);
  if (deadline) gates.push({ kind: "start_date", evidence: evidence(start, text), deadline });

  const [us, foreign] = jobCountries(location);
  if (foreign.length && !us) gates.push({ kind: "location", evidence: `${location} (${foreign.join(", ")})`, places: foreign });
  return gates;
}

const longDate = (iso: string) =>
  new Date(iso).toLocaleDateString("en-US", { month: "short", day: "2-digit", year: "numeric", timeZone: "UTC" });

const ifKnown = (value: boolean | undefined, whenTrue: Status, whenFalse: Status): Status =>
  value === undefined ? "unknown" : value ? whenTrue : whenFalse;

function evaluate(gate: Gate, profile: Profile, today: string): Check {
  const quote = gate.evidence;
  switch (gate.kind) {
    case "citizenship": {
      let status = ifKnown(profile.us_citizen, "ok", "blocker");
      if (status === "blocker" && PERMANENT_RESIDENT.test(quote) && !profile.needs_sponsorship) status = "warning";
      return { kind: "citizenship", status, message: `U.S. citizenship required: ${quote}` };
    }
    case "clearance": {
      let status: Status = "unknown";
      if (profile.has_clearance) status = "ok";
      else if (profile.us_citizen === false) status = "blocker"; // a clearance needs U.S. citizenship
      else if (profile.has_clearance === false) status = CAN_OBTAIN.test(quote) ? "warning" : "blocker";
      return { kind: "clearance", status, message: `Security clearance: ${quote}` };
    }
    case "no_sponsorship":
      return { kind: "sponsorship", status: ifKnown(profile.needs_sponsorship, "blocker", "ok"), message: `No visa sponsorship: ${quote}` };
    case "sponsorship_mixed":
      return { kind: "sponsorship", status: ifKnown(profile.needs_sponsorship, "warning", "ok"), message: `Sponsorship may not be available, ask: ${quote}` };
    case "sponsorship_offered":
      return { kind: "sponsorship", status: "ok", message: `Sponsorship mentioned: ${quote}` };
    case "location": {
      const countries = new Set((profile.work_countries ?? []).map(countryKey));
      const allowed = (gate.places ?? []).some(
        (place) => countries.has(countryKey(place)) || (REGION_COUNTRIES[place] ?? []).some((c) => countries.has(c)),
      );
      const status: Status = !countries.size ? "unknown" : allowed ? "ok" : "blocker";
      const label = status === "blocker" ? "Location outside your countries" : "Location outside the U.S.";
      return { kind: "location", status, message: `${label}: ${quote}` };
    }
    case "start_date": {
      const passed = gate.deadline! < today;
      const label = passed ? `Start date has passed (${longDate(gate.deadline!)})` : `Must start by ${longDate(gate.deadline!)}`;
      return { kind: "start_date", status: passed ? "blocker" : "warning", message: `${label}: ${quote}` };
    }
    default:
      return { kind: "onsite", status: ifKnown(profile.onsite_ok, "ok", "warning"), message: `On-site or hybrid: ${quote}` };
  }
}

const ORDER: Status[] = ["ok", "unknown", "warning", "blocker"];

export function assessJob(
  job: { description: string; location: string | null; remote: boolean },
  profile: Profile,
  today = new Date().toISOString().slice(0, 10),
): { overall: Status; checks: Check[] } {
  return assessGates(detectGates(job.description, job.location, job.remote), profile, today);
}

export function assessGates(gates: Gate[], profile: Profile, today: string): { overall: Status; checks: Check[] } {
  const checks = gates.map((gate) => evaluate(gate, profile, today));
  const overall = checks.reduce<Status>((worst, c) => (ORDER.indexOf(c.status) > ORDER.indexOf(worst) ? c.status : worst), "ok");
  return { overall, checks };
}
