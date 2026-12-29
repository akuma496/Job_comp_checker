import assert from "node:assert/strict";
import { createHash, randomBytes } from "node:crypto";
import { createServer as createHttpServer } from "node:http";
import type { AddressInfo } from "node:net";
import { memoryStorage, oauthProxy, upstream } from "mcp-use/oauth";
import { mapGoogleUser } from "../src/owner.ts";
import type { Resume } from "../src/resumes.ts";
import { createServer } from "../src/server.ts";

export type Profile = Record<string, unknown>;
export const REDIRECT = "http://127.0.0.1:9/callback";

/** Stands in for Google: signs in whoever `current` says, through the real proxy flow. */
export async function fakeGoogle() {
  const state: { current: Profile } = { current: {} };
  const http = createHttpServer((req, res) => {
    const url = new URL(req.url!, "http://localhost");
    if (url.pathname === "/authorize") {
      const back = new URL(url.searchParams.get("redirect_uri")!);
      back.searchParams.set("code", "code");
      back.searchParams.set("state", url.searchParams.get("state")!);
      res.writeHead(302, { location: back.href }).end();
    } else {
      req.resume();
      res.writeHead(200, { "content-type": "application/json" });
      res.end(JSON.stringify({ access_token: randomBytes(8).toString("hex"), token_type: "Bearer", expires_in: 3600, refresh_token: "r" }));
    }
  });
  await new Promise<void>((done) => http.listen(0, "127.0.0.1", done));
  const origin = `http://127.0.0.1:${(http.address() as AddressInfo).port}`;
  const provider = upstream({
    id: "fake",
    name: "Fake Google",
    authorizationEndpoint: `${origin}/authorize`,
    tokenEndpoint: `${origin}/token`,
    clientId: "id",
    clientSecret: "secret",
    scopes: ["email"],
    fetchUser: async () => ({ subject: String(state.current.sub), profile: state.current }),
  });
  return { state, provider, close: () => http.close() };
}

export async function startServer(options: { ownerEmail?: string; resumes?: Resume[] }, provider?: Awaited<ReturnType<typeof fakeGoogle>>["provider"]) {
  const oauth = provider && oauthProxy({ upstream: provider, storage: memoryStorage(), secret: "x".repeat(40), mapUser: mapGoogleUser });
  const server = createServer({ oauth, ...options });
  const probe = createHttpServer();
  await new Promise<void>((done) => probe.listen(0, "127.0.0.1", done));
  const port = (probe.address() as AddressInfo).port;
  await new Promise((done) => probe.close(done));
  await server.listen(port, { host: "127.0.0.1" });
  return { base: `http://localhost:${port}`, close: () => server.close() };
}

export async function rpc(base: string, method: string, params: object, token?: string) {
  const response = await fetch(`${base}/mcp`, {
    method: "POST",
    headers: {
      "content-type": "application/json",
      accept: "application/json, text/event-stream",
      "mcp-protocol-version": "2025-11-25",
      ...(token ? { authorization: `Bearer ${token}` } : {}),
    },
    body: JSON.stringify({ jsonrpc: "2.0", id: 1, method, params }),
  });
  const body = await response.text();
  const data = body.split("\n").find((line) => line.startsWith("data: "))?.slice(6) ?? body;
  return { status: response.status, body, json: (data.startsWith("{") ? JSON.parse(data) : null) as any };
}

export const call = (base: string, name: string, args: object = {}, token?: string) =>
  rpc(base, "tools/call", { name, arguments: args }, token);

/** Registers a client, approves the consent page, signs in and returns the access token. */
export async function signIn(base: string): Promise<string> {
  const json = { "content-type": "application/json" };
  const registered = await fetch(`${base}/mcp/oauth/register`, {
    method: "POST",
    headers: json,
    body: JSON.stringify({ client_name: "test", redirect_uris: [REDIRECT], token_endpoint_auth_method: "none" }),
  });
  assert.equal(registered.status, 201, "dynamic client registration works (Gemini relies on it)");
  const { client_id } = (await registered.json()) as { client_id: string };

  const verifier = randomBytes(32).toString("base64url");
  const authorize = new URL(`${base}/mcp/oauth/authorize`);
  authorize.search = new URLSearchParams({
    client_id,
    redirect_uri: REDIRECT,
    response_type: "code",
    state: "s",
    code_challenge: createHash("sha256").update(verifier).digest("base64url"),
    code_challenge_method: "S256",
    resource: `${base}/mcp`,
  }).toString();

  const cookies = new Map<string, string>();
  const browse = async (url: string, init: RequestInit = {}) => {
    const headers = { ...(init.headers as object), cookie: [...cookies].map(([k, v]) => `${k}=${v}`).join("; ") };
    const response = await fetch(url, { ...init, headers, redirect: "manual" });
    for (const cookie of response.headers.getSetCookie()) {
      const [name, ...value] = cookie.split(";")[0]!.split("=");
      cookies.set(name!, value.join("="));
    }
    return response;
  };
  const page = await browse(authorize.href);
  const html = await page.text();
  assert.equal(page.status, 200, html);
  const action = /action="([^"]+)"/.exec(html)![1]!.replaceAll("&amp;", "&");
  let response = await browse(new URL(action, authorize).href, {
    method: "POST",
    headers: { "content-type": "application/x-www-form-urlencoded", origin: base },
    body: "decision=allow",
  });
  let location = response.headers.get("location");
  for (let hop = 0; hop < 5 && location && !location.startsWith(REDIRECT); hop++) {
    response = await browse(location);
    location = response.headers.get("location");
  }
  assert.ok(location?.startsWith(REDIRECT), `sign-in stopped at ${response.status}: ${await response.text()}`);
  const token = await fetch(`${base}/mcp/oauth/token`, {
    method: "POST",
    headers: { "content-type": "application/x-www-form-urlencoded" },
    body: new URLSearchParams({
      grant_type: "authorization_code",
      code: new URL(location!).searchParams.get("code")!,
      redirect_uri: REDIRECT,
      client_id,
      code_verifier: verifier,
      resource: `${base}/mcp`,
    }),
  });
  const body = (await token.json()) as { access_token?: string };
  assert.ok(body.access_token, JSON.stringify(body));
  return body.access_token!;
}
