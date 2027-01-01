import assert from "node:assert/strict";
import { after, before, describe, test } from "node:test";
import { loadResumes } from "../src/resumes.ts";
import { call, fakeGoogle, rpc, signIn, startServer } from "./helpers.ts";

const OWNER = "owner.example@gmail.com";
const CANARY = "RESUME-CANARY-7391";
const resumes = loadResumes(JSON.stringify([{ id: "ai", title: "AI Engineer", text: `Built agents. ${CANARY}` }]));
const google = await fakeGoogle();
const owner = { sub: "1", email: OWNER, email_verified: true };

const logged: string[] = [];
for (const stream of [process.stdout, process.stderr]) {
  const write = stream.write.bind(stream);
  stream.write = ((chunk: unknown, ...rest: unknown[]) => {
    logged.push(String(chunk));
    return (write as any)(chunk, ...rest);
  }) as typeof stream.write;
}

type Server = Awaited<ReturnType<typeof startServer>>;
let server: Server;
let noOwner: Server;
let publicOnly: Server;
before(async () => {
  server = await startServer({ ownerEmail: OWNER, resumes }, google.provider);
  noOwner = await startServer({ resumes }, google.provider);
  publicOnly = await startServer({ resumes });
});
after(async () => {
  google.close();
  await Promise.all([server, noOwner, publicOnly].map((s) => s.close()));
});

async function assertRefused(base: string, token: string) {
  for (const [tool, args] of [["list_resumes", {}], ["get_resume", { resume_id: "ai" }]] as const) {
    const result = await call(base, tool, args, token);
    assert.equal(result.json?.result?.isError, true, result.body);
    assert.match(result.body, /can't read resumes/);
    assert.ok(!result.body.includes(CANARY) && !result.body.includes("AI Engineer"));
  }
}

describe("signed out", () => {
  test("can list every tool and use the public ones", async () => {
    const listed = await rpc(server.base, "tools/list", {});
    assert.deepEqual(listed.json.result.tools.map((t: any) => t.name).sort(), ["check_eligibility", "get_job", "get_resume", "list_resumes", "read_company_board", "search_jobs"]);
    assert.ok(listed.json.result.tools.every((t: any) => t.annotations.readOnlyHint === true));

    const search = await call(server.base, "search_jobs", { role: "engineer", limit: 1 });
    const found = JSON.parse(search.json.result.content[0].text);
    assert.equal(found.jobs.length, 1);
    const { job_id } = found.jobs[0];
    const job = await call(server.base, "get_job", { job_id });
    assert.ok(JSON.parse(job.json.result.content[0].text).posting_text.length > 100);
    const check = await call(server.base, "check_eligibility", { job_id, needs_sponsorship: true });
    assert.ok("overall" in JSON.parse(check.json.result.content[0].text));
  });

  test("can't read resumes, and is asked to sign in", async () => {
    for (const [tool, args] of [["list_resumes", {}], ["get_resume", { resume_id: "ai" }]] as const) {
      const result = await call(server.base, tool, args);
      assert.equal(result.status, 401, result.body);
      assert.ok(!result.body.includes(CANARY));
    }
  });

  test("can't use a made-up token", async () => {
    assert.equal((await call(server.base, "get_resume", { resume_id: "ai" }, "mcp_at_made_up")).status, 401);
  });
});

describe("signed in", () => {
  test("the owner can list and read resumes", async () => {
    google.state.current = owner;
    const token = await signIn(server.base);
    assert.match((await call(server.base, "list_resumes", {}, token)).body, /AI Engineer/);
    assert.ok((await call(server.base, "get_resume", { resume_id: "ai" }, token)).body.includes(CANARY));
  });

  const strangers: [string, Record<string, unknown>][] = [
    ["another account", { sub: "2", email: "someone.else@gmail.com", email_verified: true }],
    ["the owner's address, unverified", { sub: "3", email: OWNER, email_verified: false }],
    ["an account without an address", { sub: "4" }],
  ];
  for (const [who, profile] of strangers) {
    test(`${who} is refused`, async () => {
      google.state.current = profile;
      await assertRefused(server.base, await signIn(server.base));
    });
  }

  test("nobody can read resumes when the owner isn't set, not even the owner", async () => {
    google.state.current = owner;
    await assertRefused(noOwner.base, await signIn(noOwner.base));
  });

  test("a token from one server doesn't work on another", async () => {
    google.state.current = owner;
    const token = await signIn(noOwner.base);
    assert.equal((await call(server.base, "get_resume", { resume_id: "ai" }, token)).status, 401);
  });
});

test("without sign-in settings, the resume tools don't exist", async () => {
  const listed = await rpc(publicOnly.base, "tools/list", {});
  assert.deepEqual(listed.json.result.tools.map((t: any) => t.name).sort(), ["check_eligibility", "get_job", "read_company_board", "search_jobs"]);
  const result = await call(publicOnly.base, "get_resume", { resume_id: "ai" });
  assert.ok(!result.body.includes(CANARY));
});

test("nothing that was asked or returned is logged", async () => {
  await call(server.base, "search_jobs", { role: "ARGUMENT-CANARY-5520" });
  const all = logged.join("");
  assert.ok(!all.includes(CANARY), "resume text in the logs");
  assert.ok(!all.includes("ARGUMENT-CANARY-5520"), "tool arguments in the logs");
  assert.ok(!all.includes(OWNER), "owner address in the logs");
});
