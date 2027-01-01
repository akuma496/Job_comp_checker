import assert from "node:assert/strict";
import test from "node:test";
import { BoardError, Boards, parseBoard } from "../src/boards.ts";
import { JOBS } from "../src/bank.ts";
import { assessJob } from "../src/eligibility.ts";

const json = (data: unknown, status = 200) => new Response(JSON.stringify(data), { status });

function fake(routes: Record<string, () => Response>) {
  const urls: string[] = [];
  const fetcher = (async (url: string, init: RequestInit) => {
    urls.push(url);
    assert.equal(init.redirect, "error");
    return routes[url]?.() ?? json({}, 404);
  }) as unknown as typeof fetch;
  return { boards: new Boards(fetcher), urls };
}

test("links, short names and job ids name the same board", () => {
  const cases: [string, string, string | undefined][] = [
    ["https://jobs.ashbyhq.com/Acme%20Labs/12ab-34?utm=x", "ashby|Acme Labs", "12ab-34"],
    ["ashby/Acme%20Labs/12ab-34", "ashby|Acme Labs", "12ab-34"],
    ["https://boards.greenhouse.io/embed/job_board?for=acme", "greenhouse|acme", undefined],
    ["https://job-boards.greenhouse.io/acme/jobs/123", "greenhouse|acme", "123"],
    ["https://jobs.lever.co/Acme/ab-1/apply", "lever|Acme", "ab-1"],
    ["https://apply.workable.com/acme/j/AB12/", "workable|acme", "AB12"],
    ["https://jobs.smartrecruiters.com/Acme/7439-ai-engineer", "smartrecruiters|Acme", "7439"],
    ["lever/acme", "lever|acme", undefined],
  ];
  for (const [input, board, id] of cases) {
    const ref = parseBoard(input);
    assert.deepEqual([`${ref.ats}|${ref.token}`, ref.postingId], [board, id], input);
  }
  for (const job of JOBS) assert.ok(parseBoard(job.id).postingId, job.id);
});

test("anything else is refused before a request is made", async () => {
  const bad = [
    "", "acme", "https://example.com/acme", "http://169.254.169.254/latest", "https://jobs.lever.co.evil.example/acme", "https://jobs.lever.co@evil.example/acme",
    "https://jobs.lever.co/", "lever/..", "lever/%2e%2e", "lever/a%2Fb", "lever/a?b", "lever/a#b", "lever/%zz", "constructor/acme", "workday/acme",
    "https://apply.workable.com/j/AB12", "https://boards.greenhouse.io/embed/job_board",
  ];
  for (const input of bad) assert.throws(() => parseBoard(input), BoardError, input);
});

test("a board is read once, filtered, and its postings keep the closing section", async () => {
  const posting = {
    id: "p1", text: "AI Engineer", categories: { location: "New York, NY" }, hostedUrl: "https://jobs.lever.co/acme/p1",
    descriptionPlain: "Build agents.", lists: [{ text: "You have", content: "<li>Python &amp; SQL</li>" }], additionalPlain: "We are unable to sponsor visas.",
  };
  const { boards, urls } = fake({
    "https://api.lever.co/v0/postings/acme?mode=json": () => json([posting, { ...posting, id: "p2", text: "Chair designer" }]),
    "https://api.lever.co/v0/postings/acme/p1?mode=json": () => json(posting),
  });
  const ref = parseBoard("lever/acme");
  const result = await boards.search(ref, { role: "ai engineer", location: "New York" });
  assert.deepEqual([result.open_jobs, result.matching, result.jobs[0]!.job_id], [2, 1, "lever/acme/p1"]);
  assert.equal((await boards.search(ref, { role: "ai" })).matching, 1, "whole words: chair is not ai");
  assert.equal(urls.length, 1);
  const job = await boards.posting(parseBoard("lever/acme/p1"));
  assert.match(job!.description, /Python & SQL[\s\S]*unable to sponsor/);
  assert.equal(await boards.posting(parseBoard("lever/acme/gone")), null);
});

test("a failed read is never reported as a closed job, and isn't remembered", async () => {
  let status = 503;
  const { boards } = fake({ "https://api.ashbyhq.com/posting-api/job-board/acme": () => json({ jobs: [{ id: "A1", title: "Engineer" }] }, status) });
  await assert.rejects(boards.posting(parseBoard("ashby/acme/a1")), /doesn't mean the job is closed/);
  status = 200;
  assert.equal((await boards.posting(parseBoard("ashby/acme/a1")))!.title, "Engineer");
  assert.equal(await boards.posting(parseBoard("ashby/acme/b2")), null);
  await assert.rejects(boards.search(parseBoard("ashby/nobody")), /No ashby job board/);
});

test("live reads are capped per minute", async () => {
  const { boards, urls } = fake({});
  const results = await Promise.allSettled(Array.from({ length: 70 }, (_, i) => boards.search(parseBoard(`ashby/c${i}`))));
  assert.equal(urls.length, 60);
  assert.match(String((results[69] as PromiseRejectedResult).reason), /Too many live board reads/);
});

test("a job listed once per location is one job", async () => {
  const row = { shortcode: "AB", title: "Engineer", country: "United States" };
  const { boards } = fake({
    "https://apply.workable.com/api/v1/widget/accounts/acme?details=true": () => json({ jobs: [{ ...row, city: "Austin" }, { ...row, city: "Boston" }] }),
  });
  const { jobs } = await boards.search(parseBoard("workable/acme"));
  assert.deepEqual(jobs.map((j) => j.location), ["Austin, United States; Boston, United States"]);
});

test("a visa rule written with HTML symbols is still found", async () => {
  const content = "&lt;p&gt;Pay: $1 &amp;mdash; $2&lt;/p&gt;&lt;p&gt;We can&amp;rsquo;t sponsor visas for this role.&lt;/p&gt;";
  const { boards } = fake({ "https://boards-api.greenhouse.io/v1/boards/acme/jobs/7": () => json({ id: 7, title: "Engineer", content }) });
  const job = (await boards.posting(parseBoard("greenhouse/acme/7")))!;
  assert.equal(job.description, "Pay: $1 — $2\nWe can’t sponsor visas for this role.");
  assert.equal(assessJob(job, { needs_sponsorship: true }).overall, "blocker");
});
