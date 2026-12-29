// Makes the RESUMES_JSON value from resume files, with contact details removed, and saves it
// in ../data/private (never tracked by git). From mcp_server/:
//
//   npm run prepare-resumes -- "AI Engineer=../data/resumes/my_ai_resume.tex" "Backend=../data/resumes/backend.pdf"
import { execFileSync } from "node:child_process";
import { existsSync, writeFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import path from "node:path";
import { removeContactDetails } from "../src/resumes.ts";

const repo = path.join(path.dirname(fileURLToPath(import.meta.url)), "..", "..");
const python = [".venv/Scripts/python.exe", ".venv/bin/python"].map((p) => path.join(repo, p)).find(existsSync) ?? "python";
const output = path.join(repo, "data", "private", "mcp_resumes.json");

const resumes = process.argv.slice(2).map((arg) => {
  const at = arg.indexOf("=");
  const [title, file] = [arg.slice(0, at).trim(), path.resolve(arg.slice(at + 1))];
  if (at < 1 || !existsSync(file)) throw new Error(`Expected "Title=path/to/resume", got: ${arg}`);
  const code = "import sys; from resume.parser import extract_raw_text; sys.stdout.buffer.write(extract_raw_text(sys.argv[1]).encode())";
  const raw = execFileSync(python, ["-c", code, file], { cwd: repo, encoding: "utf8" });
  const text = removeContactDetails(raw).trim();
  if (!text) throw new Error(`No text found in ${file}`);
  const removed = (text.match(/\[(?:email|phone|address) removed\]/g) ?? []).length;
  console.log(`${title}: ${text.length} characters, ${removed} contact details removed`);
  return { id: title.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, ""), title, text };
});
if (!resumes.length) throw new Error('Give at least one "Title=path/to/resume".');
if (new Set(resumes.map((r) => r.id)).size !== resumes.length) throw new Error("Two resumes have the same title.");
writeFileSync(output, JSON.stringify(resumes));
console.log(`Saved to ${output}. Read it before you upload it anywhere.`);
