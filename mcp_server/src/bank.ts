import { gunzipSync } from "node:zlib";
import { BANK_GZIP_BASE64 } from "./bank.generated.ts";
import { countryKey, jobCountries } from "./eligibility.ts";

export interface Requirement {
  type: string;
  category: string;
  text: string;
  confidence: number;
  why: string | null;
}

export interface Job {
  id: string;
  company: string;
  title: string;
  location: string | null;
  remote: boolean;
  department: string | null;
  seniority: string | null;
  url: string | null;
  collected: string;
  description: string;
  requirements: Requirement[];
}

interface BankFile {
  company: string;
  ats_type: string;
  board_token: string;
  jobs: (Omit<Job, "id" | "company"> & { external_id: string })[];
}

export const BANK = JSON.parse(gunzipSync(Buffer.from(BANK_GZIP_BASE64, "base64")).toString("utf8")) as BankFile[];

export const JOBS: Job[] = BANK.flatMap((file) =>
  file.jobs.map(({ external_id, ...job }) => ({
    ...job,
    id: `${file.ats_type}/${file.board_token}/${external_id}`,
    company: file.company,
  })),
);

const BY_ID = new Map(JOBS.map((job) => [job.id, job]));

export function getJob(id: string): Job | undefined {
  return BY_ID.get(id.trim());
}

const YEARS_RE =
  /\b(\d{1,2})\s*(?:\+|(?:-|–|to)\s*\d{1,2})?\s*\+?\s*years?\b[^.\n]{0,60}?\bexperience/gi;

/** The smallest years-of-experience figure stated, like matching/experience.py. */
export function yearsAsked(text: string): number | null {
  const values = [...text.matchAll(YEARS_RE)].map((m) => Number(m[1])).filter((n) => n > 0 && n <= 20);
  return values.length ? Math.min(...values) : null;
}

/** Lower case, with + # and . kept inside words, so "C++", "C#" and "Node.js" stay whole. */
export function words(text: string): string[] {
  return (text.toLowerCase().match(/[\p{L}\p{N}+#.]+/gu) ?? []).map((w) => w.replace(/^\.+|\.+$/g, "")).filter(Boolean);
}

function padded(text: string): string {
  return ` ${words(text).join(" ")} `;
}

const HAYSTACKS = new Map(
  JOBS.map((job) => [
    job.id,
    {
      title: padded(job.title),
      all: padded([job.title, job.company, job.department, job.description, ...job.requirements.map((r) => r.text)].join(" ")),
      years: yearsAsked(job.description),
    },
  ]),
);

export interface SearchOptions {
  role?: string | undefined;
  skills?: string[] | undefined;
  location?: string | undefined;
  remote_only?: boolean | undefined;
  max_years?: number | undefined;
  limit?: number | undefined;
}

export function matchesLocation(job: Job, wanted: string): boolean {
  const key = countryKey(wanted);
  if (key === "remote") return job.remote || /remote/i.test(job.location ?? "");
  const [us, foreign] = jobCountries(job.location);
  if (key === "united states") return us;
  if (foreign.some((name) => countryKey(name) === key)) return true;
  return padded(job.location ?? "").includes(padded(wanted));
}

export function searchJobs(options: SearchOptions) {
  const roleWords = words(options.role ?? "");
  const skills = (options.skills ?? []).map(padded).filter((s) => s.trim());
  const found: { job: Job; years: number | null }[] = [];
  for (const job of JOBS) {
    const hay = HAYSTACKS.get(job.id)!;
    if (options.max_years !== undefined && hay.years !== null && hay.years > options.max_years) continue;
    if (!roleWords.every((w) => hay.title.includes(` ${w} `))) continue;
    if (!skills.every((s) => hay.all.includes(s))) continue;
    if (options.remote_only && !matchesLocation(job, "remote")) continue;
    if (options.location?.trim() && !matchesLocation(job, options.location)) continue;
    found.push({ job, years: hay.years });
  }
  found.sort((a, b) => b.job.collected.localeCompare(a.job.collected) || a.job.id.localeCompare(b.job.id));
  const limit = Math.min(Math.max(options.limit ?? 10, 1), 25);
  return {
    total: found.length,
    jobs: found.slice(0, limit).map(({ job, years }) => ({
      job_id: job.id,
      title: job.title,
      company: job.company,
      location: job.location,
      remote: job.remote,
      years_experience_asked: years,
      collected: job.collected,
      url: job.url,
    })),
  };
}
