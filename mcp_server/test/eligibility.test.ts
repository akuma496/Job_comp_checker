import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { JOBS } from "../src/bank.ts";
import { assessGates, detectGates, type Profile } from "../src/eligibility.ts";

const read = (name: string) => JSON.parse(readFileSync(new URL(name, import.meta.url), "utf8"));
type Answer = [string, [string, string, string][]];
const golden = read("./eligibility_golden.json") as { today: string; profiles: Profile[]; bank: Record<string, Answer[]>; cases: Answer[][] };
const cases = read("./eligibility_cases.json") as [string | null, string | null, boolean][];

function answers(description: string, location: string | null, remote: boolean) {
  const gates = detectGates(description, location, remote);
  return golden.profiles.map((profile) => {
    const { overall, checks } = assessGates(gates, profile, golden.today);
    return [overall, checks.map((c) => [c.kind, c.status, c.message])];
  });
}

test("every job bank posting gets the same answer as the Python version", () => {
  assert.deepEqual(JOBS.map((j) => j.id).sort(), Object.keys(golden.bank).sort());
  for (const job of JOBS) assert.deepEqual(answers(job.description, job.location, job.remote), golden.bank[job.id], job.id);
});

test("the Python tests' own sentences get the same answer", () => {
  assert.equal(cases.length, golden.cases.length);
  cases.forEach(([text, location, remote], i) => assert.deepEqual(answers(text ?? "", location, remote), golden.cases[i], text ?? ""));
});
