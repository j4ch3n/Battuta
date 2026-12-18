import { handle, type Env } from "./app";

export default {
  fetch: (req, env) => handle(req, env),
} satisfies ExportedHandler<Env>;
