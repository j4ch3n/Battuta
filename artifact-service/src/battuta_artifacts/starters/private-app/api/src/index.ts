import { handle, type Env } from "./app";
import { verifyAccess } from "./access";

export default {
  fetch: (req, env) => handle(req, env, verifyAccess),
} satisfies ExportedHandler<Env>;
