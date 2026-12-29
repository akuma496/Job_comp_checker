import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import test from "node:test";
import { BANK, getJob, JOBS, searchJobs } from "../src/bank.ts";
import { optionsFromEnv } from "../src/config.ts";
import { isOwner } from "../src/owner.ts";
import { loadResumes, removeContactDetails } from "../src/resumes.ts";
// @ts-expect-error a plain script without types
import { readBank } from "../scripts/bundle-bank.mjs";

test("the bundled job bank is up to date (npm run bundle-bank)", () => {
  assert.ok(JSON.stringify(BANK) === JSON.stringify(readBank()));
});

test("search filters narrow the results", () => {
  const all = searchJobs({ limit: 25 });
  assert.equal(all.total, JOBS.length);
  assert.equal(all.jobs.length, 25);
  const us = searchJobs({ location: "USA" });
  const france = searchJobs({ location: "France" });
  assert.ok(us.total > 0 && france.total > 0 && us.total + france.total <= all.total);
  assert.ok(searchJobs({ location: "Paris" }).total <= france.total);
  assert.ok(searchJobs({ remote_only: true }).jobs.every((j) => j.remote || /remote/i.test(j.location ?? "")));
  assert.ok(searchJobs({ max_years: 2, limit: 25 }).jobs.every((j) => (j.years_experience_asked ?? 0) <= 2));
  assert.ok(searchJobs({ skills: ["python"], limit: 25 }).jobs.every((j) => /python/i.test(JSON.stringify(getJob(j.job_id)))));
  const engineers = searchJobs({ role: "Engineer", limit: 25 });
  assert.ok(engineers.total > 0 && engineers.jobs.every((j) => /engineer/i.test(j.title)));
  assert.equal(searchJobs({ role: "zzzz" }).total, 0);
});

test("contact details are removed and the rest is kept", () => {
  const kept = ["Oct 2021 -- Jul 2024", "1,200+ tests", "3 hours to 45 minutes", "2021 - 2024", "Tempe, AZ", "linkedin.com/in/some-one15", "25,342 events", "drive 40 percent", "OAuth 2.1"];
  const removed = ["+1 (555) 012-3456", "555-012-3456", "555.012.3456", "+91 98765 43210", "a.person+jobs@mail.example.com", "123 N Main Street, Apt 4", "1500 East University Dr", "85281"];
  const text = removeContactDetails(`${kept.join(" | ")} | ${removed.slice(0, -1).join(" | ")} | Tempe, AZ 85281`);
  for (const part of kept) assert.ok(text.includes(part), `lost: ${part}`);
  for (const part of removed) assert.ok(!text.includes(part), `kept: ${part}`);
  assert.equal(loadResumes('[{"id":"a","title":"A","text":"call 555-012-3456"}]')[0]!.text, "call [phone removed]");
});

test("a broken RESUMES_JSON gives no resumes and doesn't print it", (t) => {
  const error = t.mock.method(console, "error", () => {});
  for (const bad of ["{oops SECRET", '{"id":"SECRET"}', '[{"id":"SECRET"}]', "[null]"]) assert.deepEqual(loadResumes(bad), []);
  assert.ok(!JSON.stringify(error.mock.calls.map((c) => c.arguments)).includes("SECRET"));
  assert.deepEqual(loadResumes(undefined), []);
});

test("only a Google-vouched address counts as the owner's", () => {
  const user = { id: "1", email: "Me@gmail.com", emailVerified: true };
  assert.ok(isOwner(user, " me@gmail.com "));
  for (const owner of [undefined, "", "  "]) assert.ok(!isOwner(user, owner));
  assert.ok(!isOwner(undefined, "me@gmail.com"));
  assert.ok(!isOwner({ id: "1", emailVerified: true }, ""));
  assert.ok(!isOwner({ ...user, email: "me@other.example" }, "me@other.example"));
  assert.ok(isOwner({ ...user, email: "me@other.example", hostedDomain: "other.example" }, "me@other.example"));
});

test("half-finished sign-in settings stop the server", (t) => {
  t.mock.method(console, "warn", () => {});
  const full = { GOOGLE_CLIENT_ID: "a", GOOGLE_CLIENT_SECRET: "b", MCP_USE_OAUTH_SECRET: "x".repeat(32) };
  assert.deepEqual(optionsFromEnv({ RESUMES_JSON: "[]" }), {});
  assert.ok(optionsFromEnv(full).oauth);
  for (const change of [{ GOOGLE_CLIENT_SECRET: "" }, { MCP_USE_OAUTH_SECRET: "short" }, { UPSTASH_REDIS_REST_URL: "https://x.example" }]) {
    assert.throws(() => optionsFromEnv({ ...full, ...change }));
  }
});

test("no private file or field would be tracked by git", () => {
  const git = (...args: string[]) => execFileSync("git", args, { encoding: "utf8" }).split("\n").filter(Boolean);
  const files = git("ls-files", "--cached", "--others", "--exclude-standard", ".");
  assert.ok(files.length > 5);
  assert.deepEqual(files.filter((f) => /(^|\/)\.env(?!\.example$)|resumes?.*\.json$|\.(pdf|docx|tex|db)$|node_modules/i.test(f)), []);
  const allowed = ["id", "company", "title", "location", "remote", "department", "seniority", "url", "collected", "description", "requirements"];
  for (const job of JOBS) assert.deepEqual(Object.keys(job).filter((k) => !allowed.includes(k)), []);
});
