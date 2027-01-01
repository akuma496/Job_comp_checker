import { matchesLocation, words, type Job } from "./bank.ts";
import { stripHtml } from "./eligibility.ts";

// Live reads of public company job boards, like ingestion/*.py. Requests only ever go to the
// five API hosts below: a pasted link picks the board, it is never fetched itself.

export class BoardError extends Error {}

type Ats = "greenhouse" | "lever" | "ashby" | "workable" | "smartrecruiters";
export interface BoardRef {
  ats: Ats;
  token: string;
  /** Set when the link or job_id named one posting. */
  postingId?: string | undefined;
}

const HOSTS: Record<string, Ats> = {
  "boards.greenhouse.io": "greenhouse",
  "job-boards.greenhouse.io": "greenhouse",
  "jobs.lever.co": "lever",
  "jobs.ashbyhq.com": "ashby",
  "apply.workable.com": "workable",
  "jobs.smartrecruiters.com": "smartrecruiters",
  "careers.smartrecruiters.com": "smartrecruiters",
};
const SYSTEMS = new Set<string>(Object.values(HOSTS));
const TOKEN = /^(?!\.+$)[\w. -]{1,100}$/;
const POSTING_ID = /^[\w-]{1,100}$/;
const USAGE =
  "Give a job board link such as https://jobs.ashbyhq.com/acme, or a board like ashby/acme. Supported: Greenhouse, Lever, " +
  "Ashby, Workable and SmartRecruiters. For any other careers page, open it yourself.";

const decode = (text: string) => {
  try {
    return decodeURIComponent(text);
  } catch {
    throw new BoardError(USAGE);
  }
};

/** Accepts a board link, a posting link, "ats/token" or a job_id ("ats/token/id"). */
export function parseBoard(input: string): BoardRef {
  const text = input.trim();
  let ats: string | undefined;
  let parts: string[];
  if (/^https?:\/\//i.test(text)) {
    if (!URL.canParse(text)) throw new BoardError(USAGE);
    const url = new URL(text);
    ats = HOSTS[url.hostname];
    parts = url.pathname.split("/").filter(Boolean);
    if (ats === "greenhouse" && parts[0] === "embed") parts = [url.searchParams.get("for") ?? "", url.searchParams.get("token") ?? ""];
    else if (ats === "greenhouse" && parts[1] === "jobs") parts.splice(1, 1);
    else if (ats === "workable" && parts[0] === "j") {
      throw new BoardError("This Workable link doesn't say which company it belongs to. Open it and use the company's apply.workable.com/<company> link.");
    } else if (ats === "workable" && parts[1] === "j") parts.splice(1, 1);
    else if (ats === "smartrecruiters") parts = [parts[0] ?? "", /^\d+/.exec(parts[1] ?? "")?.[0] ?? ""];
  } else {
    [ats, ...parts] = text.split("/");
  }
  const token = decode(parts[0] ?? "");
  const postingId = decode(parts[1] ?? "");
  if (!ats || !SYSTEMS.has(ats) || !TOKEN.test(token)) throw new BoardError(USAGE);
  return { ats: ats as Ats, token, postingId: POSTING_ID.test(postingId) ? postingId : undefined };
}

type Json = any;
type Listing = { jobs: Job[]; complete: boolean };
type Get = (url: string) => Promise<Json | null>; // null: the board answered 404

const text = (value: unknown) => (typeof value === "string" && value.trim() ? value.trim() : null);
const list = (value: unknown): Json[] => (Array.isArray(value) ? value : []);

function job(ref: BoardRef, id: unknown, fields: Partial<Job>): Job {
  return {
    id: `${ref.ats}/${encodeURIComponent(ref.token)}/${id}`,
    company: decode(ref.token),
    title: "",
    location: null,
    remote: false,
    department: null,
    seniority: null,
    url: null,
    collected: new Date().toISOString().slice(0, 10),
    description: "",
    requirements: [],
    ...fields,
  };
}

const greenhouse = (ref: BoardRef, j: Json) => {
  const location = text(j.location?.name);
  return job(ref, j.id, {
    title: text(j.title) ?? "",
    location,
    remote: /remote/i.test(location ?? ""),
    department: list(j.departments).map((d) => d?.name).filter(Boolean).join(", ") || null,
    url: text(j.absolute_url),
    description: stripHtml(j.content ?? ""),
  });
};

const lever = (ref: BoardRef, j: Json) =>
  job(ref, j.id, {
    title: text(j.text) ?? "",
    location: text(j.categories?.location),
    remote: j.workplaceType === "remote",
    department: text(j.categories?.team),
    seniority: text(j.categories?.commitment),
    url: text(j.hostedUrl),
    // The closing section is where many companies put visa and clearance rules.
    description: [
      stripHtml(j.descriptionPlain || j.description || ""),
      ...list(j.lists).map((s) => `${s.text ?? ""}\n${stripHtml(s.content ?? "")}`),
      stripHtml(j.additionalPlain || j.additional || ""),
    ].filter((s) => s.trim()).join("\n\n"),
  });

const ashby = (ref: BoardRef, j: Json) =>
  job(ref, j.id, {
    title: text(j.title) ?? "",
    location: [j.location, ...list(j.secondaryLocations).map((l) => l?.location)].filter(Boolean).join("; ") || null,
    remote: Boolean(j.isRemote),
    department: text(j.department),
    seniority: text(j.employmentType),
    url: text(j.jobUrl),
    description: stripHtml(j.descriptionHtml ?? ""),
  });

const workable = (ref: BoardRef, j: Json) =>
  job(ref, j.shortcode, {
    title: text(j.title) ?? "",
    location: [j.city, j.state, j.country].filter(Boolean).join(", ") || null,
    remote: String(j.telecommuting).toLowerCase() === "true",
    department: text(j.department),
    seniority: text(j.experience) ?? text(j.employment_type),
    url: text(j.url) ?? text(j.shortlink),
    description: stripHtml(j.description ?? ""),
  });

const smartrecruiters = (ref: BoardRef, j: Json) =>
  job(ref, j.id, {
    title: text(j.name) ?? "",
    location: text(j.location?.fullLocation) ?? text(j.location?.city),
    remote: Boolean(j.location?.remote),
    department: text(j.department?.label),
    seniority: text(j.experienceLevel?.label),
    url: text(j.postingUrl) ?? `https://jobs.smartrecruiters.com/${encodeURIComponent(ref.token)}/${j.id}`,
    description: ["jobDescription", "qualifications", "additionalInformation"]
      .map((key) => j.jobAd?.sections?.[key])
      .filter((s) => s?.text)
      .map((s) => `${s.title ?? ""}\n${stripHtml(s.text)}`.trim())
      .join("\n\n"),
  });

interface System {
  list(ref: BoardRef, token: string, get: Get): Promise<Listing | null>;
  /** One posting by id. Without it the listing already holds every description. */
  one?(ref: BoardRef, token: string, id: string, get: Get): Promise<Job | null>;
}
const all = (rows: Json[], ref: BoardRef, read: (ref: BoardRef, j: Json) => Job): Listing => ({ jobs: rows.map((j) => read(ref, j)), complete: true });

const SR_PAGES = 5;
const READERS: Record<Ats, System> = {
  greenhouse: {
    async list(ref, token, get) {
      const data = await get(`https://boards-api.greenhouse.io/v1/boards/${token}/jobs`);
      return data && all(list(data.jobs), ref, greenhouse);
    },
    async one(ref, token, id, get) {
      const data = await get(`https://boards-api.greenhouse.io/v1/boards/${token}/jobs/${id}`);
      return data && greenhouse(ref, data);
    },
  },
  lever: {
    async list(ref, token, get) {
      const data = await get(`https://api.lever.co/v0/postings/${token}?mode=json`);
      return data && all(list(data), ref, lever);
    },
    async one(ref, token, id, get) {
      const data = await get(`https://api.lever.co/v0/postings/${token}/${id}?mode=json`);
      return data && lever(ref, data);
    },
  },
  ashby: {
    async list(ref, token, get) {
      const data = await get(`https://api.ashbyhq.com/posting-api/job-board/${token}`);
      return data && all(list(data.jobs).filter((j) => j.isListed !== false), ref, ashby);
    },
  },
  workable: {
    async list(ref, token, get) {
      const data = await get(`https://apply.workable.com/api/v1/widget/accounts/${token}?details=true`);
      return data && all(list(data.jobs).filter((j) => j.shortcode), ref, workable);
    },
  },
  smartrecruiters: {
    async list(ref, token, get) {
      const rows: Json[] = [];
      for (let page = 0; page < SR_PAGES; page++) {
        const data = await get(`https://api.smartrecruiters.com/v1/companies/${token}/postings?limit=100&offset=${page * 100}`);
        if (!data) return null;
        const batch = list(data.content);
        rows.push(...batch);
        if (batch.length < 100 || rows.length >= data.totalFound) return all(rows, ref, smartrecruiters);
      }
      return { ...all(rows, ref, smartrecruiters), complete: false };
    },
    async one(ref, token, id, get) {
      const data = await get(`https://api.smartrecruiters.com/v1/companies/${token}/postings/${id}`);
      return data && smartrecruiters(ref, data);
    },
  },
};

/** Workable lists a job once per location, all with the same id. */
function mergeLocations(jobs: Job[]): Job[] {
  const byId = new Map<string, Job>();
  for (const next of jobs) {
    const first = byId.get(next.id);
    if (!first) byId.set(next.id, { ...next });
    else first.location = [...new Set([first.location, next.location].filter(Boolean))].join("; ") || null;
  }
  return [...byId.values()];
}

const TIMEOUT_MS = 15_000;
const MAX_BYTES = 20_000_000;
const CACHE_MS = 10 * 60_000;
const CACHE_BOARDS = 8;
const REQUESTS_PER_MINUTE = 60;

export interface BoardSearch {
  role?: string | undefined;
  location?: string | undefined;
  remote_only?: boolean | undefined;
  limit?: number | undefined;
}

export class Boards {
  #fetch: typeof fetch;
  #cache = new Map<string, { at: number; listing: Promise<Listing> }>();
  #recent: number[] = [];

  constructor(fetcher: typeof fetch = fetch) {
    this.#fetch = fetcher;
  }

  #get: Get = async (url) => {
    // The server is public, so this keeps strangers from using it to flood a job board.
    const now = Date.now();
    this.#recent = this.#recent.filter((at) => now - at < 60_000);
    if (this.#recent.length >= REQUESTS_PER_MINUTE) throw new BoardError("Too many live board reads right now. Try again in a minute.");
    this.#recent.push(now);
    try {
      const response = await this.#fetch(url, {
        headers: { "user-agent": "job-comp-checker/0.2", accept: "application/json" },
        redirect: "error",
        signal: AbortSignal.timeout(TIMEOUT_MS),
      });
      if (response.status === 404) {
        await response.body?.cancel();
        return null;
      }
      if (!response.ok || !response.body) {
        await response.body?.cancel();
        throw new BoardError(`The job board answered with an error (${response.status}). That doesn't mean the job is closed.`);
      }
      const chunks: Uint8Array[] = [];
      let size = 0;
      for await (const chunk of response.body) {
        size += chunk.length;
        if (size > MAX_BYTES) throw new BoardError("This job board is too large to read here. Open its page instead.");
        chunks.push(chunk);
      }
      return JSON.parse(Buffer.concat(chunks).toString("utf8"));
    } catch (error) {
      if (error instanceof BoardError) throw error;
      throw new BoardError("Couldn't read the job board just now. That doesn't mean the job is closed.");
    }
  };

  #list(ref: BoardRef): Promise<Listing> {
    const key = `${ref.ats}/${ref.token}`;
    const hit = this.#cache.get(key);
    if (hit && Date.now() - hit.at < CACHE_MS) return hit.listing;
    const listing = READERS[ref.ats].list(ref, encodeURIComponent(ref.token), this.#get).then((found) => {
      if (!found) throw new BoardError(`No ${ref.ats} job board called "${ref.token}". Check the company's careers page for the right link.`);
      return { ...found, jobs: mergeLocations(found.jobs) };
    });
    this.#cache.delete(key);
    this.#cache.set(key, { at: Date.now(), listing });
    listing.catch(() => this.#cache.get(key)?.listing === listing && this.#cache.delete(key));
    if (this.#cache.size > CACHE_BOARDS) this.#cache.delete(this.#cache.keys().next().value!);
    return listing;
  }

  async search(ref: BoardRef, options: BoardSearch = {}) {
    const { jobs, complete } = await this.#list(ref);
    const roleWords = words(options.role ?? "");
    const found = jobs.filter((j) => {
      const title = new Set(words(j.title));
      return (
        roleWords.every((w) => title.has(w)) &&
        (!options.remote_only || matchesLocation(j, "remote")) &&
        (!options.location?.trim() || matchesLocation(j, options.location))
      );
    });
    return {
      board: `${ref.ats}/${encodeURIComponent(ref.token)}`,
      open_jobs: jobs.length,
      ...(complete ? {} : { note: `Only the first ${jobs.length} jobs were read.` }),
      // SmartRecruiters answers the same way for an unknown company and one with no jobs.
      ...(jobs.length ? {} : { note: "No open jobs. Check that the company name in the link is right." }),
      matching: found.length,
      jobs: found.slice(0, options.limit ?? 15).map((j) => ({
        job_id: j.id, title: j.title, location: j.location, remote: j.remote, department: j.department, url: j.url,
      })),
    };
  }

  /** The posting as it is now, or null when the board no longer lists it. */
  async posting(ref: BoardRef): Promise<Job | null> {
    const id = ref.postingId;
    if (!id) throw new BoardError("That names a company, not one job. Use read_company_board first.");
    const { one } = READERS[ref.ats];
    if (one) return one(ref, encodeURIComponent(ref.token), encodeURIComponent(id), this.#get);
    const { jobs } = await this.#list(ref);
    return jobs.find((j) => j.id.split("/")[2]!.toLowerCase() === id.toLowerCase()) ?? null;
  }
}
