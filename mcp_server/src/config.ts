import { google, memoryStorage, oauthProxy } from "mcp-use/oauth";
import { upstashStorage } from "mcp-use/oauth/storage";
import { mapGoogleUser } from "./owner.ts";
import { loadResumes } from "./resumes.ts";
import type { ServerOptions } from "./server.ts";

type Env = Record<string, string | undefined>;

/** Settings from the environment. With no sign-in settings, only the public tools exist.
 *  Half-finished settings stop the server instead of quietly weakening it. */
export function optionsFromEnv(env: Env): ServerOptions {
  const { GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET, MCP_USE_OAUTH_SECRET, UPSTASH_REDIS_REST_URL, UPSTASH_REDIS_REST_TOKEN } = env;
  if (!GOOGLE_CLIENT_ID && !GOOGLE_CLIENT_SECRET) {
    if (env.RESUMES_JSON) console.warn("RESUMES_JSON is set but Google sign-in isn't, so the resume tools are off.");
    return {};
  }
  if (!GOOGLE_CLIENT_ID || !GOOGLE_CLIENT_SECRET) throw new Error("Set both GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET.");
  if ((MCP_USE_OAUTH_SECRET ?? "").length < 32) throw new Error("MCP_USE_OAUTH_SECRET needs at least 32 characters.");
  if (Boolean(UPSTASH_REDIS_REST_URL) !== Boolean(UPSTASH_REDIS_REST_TOKEN)) {
    throw new Error("Set both UPSTASH_REDIS_REST_URL and UPSTASH_REDIS_REST_TOKEN.");
  }
  if (!env.OWNER_EMAIL?.trim()) console.warn("OWNER_EMAIL is not set, so nobody can read the resumes.");
  return {
    oauth: oauthProxy({
      upstream: google({ clientId: GOOGLE_CLIENT_ID, clientSecret: GOOGLE_CLIENT_SECRET, scopes: ["email", "profile"] }),
      secret: MCP_USE_OAUTH_SECRET!,
      // mcp-use refuses memoryStorage() anywhere but localhost, so a deployment without Upstash won't start.
      storage: UPSTASH_REDIS_REST_URL
        ? upstashStorage({ url: UPSTASH_REDIS_REST_URL, token: UPSTASH_REDIS_REST_TOKEN! })
        : memoryStorage(),
      mapUser: mapGoogleUser,
    }),
    ownerEmail: env.OWNER_EMAIL,
    resumes: loadResumes(env.RESUMES_JSON),
  };
}
