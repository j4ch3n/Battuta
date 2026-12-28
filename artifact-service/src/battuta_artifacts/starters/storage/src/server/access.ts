// Who may use the app's files. Edit canAccessFile for your app; the file routes call it on the server for every
// request before the bucket is touched. Only an explicit `true` allows. `false`, a throw, or no result refuses with 403.
//
// Starting rule: an app that battuta-artifact marked private allows (Cloudflare Access protects its host). A public
// app, or any app without that marker, refuses everything until you replace this rule. Hiding a button in the page
// is not access control; this function is.

export type FileAction = "list" | "read" | "write" | "delete";

// `request` has the method, URL and headers (cookies included) but no body. `target` is the file key; for "list" it is
// the requested prefix ("" when none was asked for). `visibility` is the Worker's BATTUTA_APP_VISIBILITY variable
// (undefined when the app has none).
export type FileAccess = (
  request: Request,
  action: FileAction,
  target: string,
  visibility?: string,
) => boolean | Promise<boolean>;

// battuta-artifact sets BATTUTA_APP_VISIBILITY to "private" for a private app and sets nothing for a public one.
// Only that exact value allows; a missing marker or any other value refuses.
export const canAccessFile: FileAccess = (_request, _action, _target, visibility) =>
  visibility === "private";
