// The app's R2 file bucket binding. battuta-artifact binds it as FILES: a local bucket in preview, the app's own bucket on deploy.

export interface AppFiles {
  FILES: R2Bucket;
}
