import { optionsFromEnv } from "./config.ts";
import { createServer } from "./server.ts";

export default createServer(optionsFromEnv(process.env));
