import { createFileRoute } from "@tanstack/react-router";
import { env } from "cloudflare:workers";
import type { AppFiles } from "../../storage";
import { canAccessFile } from "../../server/access";
import { handleFiles } from "../../server/files";

// The app's file API. The request body is passed to R2 as a stream; it is never read into memory here.
function files({
  request,
  params,
}: {
  request: Request;
  params: { _splat?: string };
}): Promise<Response> {
  const { FILES, BATTUTA_APP_VISIBILITY } = env as unknown as AppFiles & {
    BATTUTA_APP_VISIBILITY?: string;
  };
  return handleFiles(request, FILES, params._splat ?? "", canAccessFile, BATTUTA_APP_VISIBILITY);
}

export const Route = createFileRoute("/files/$")({
  server: { handlers: { GET: files, PUT: files, DELETE: files, POST: files, PATCH: files } },
});
