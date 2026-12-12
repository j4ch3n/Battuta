/** Settle with the signal's reason when it aborts first, so a deadline is reported as a timeout. */
export async function abortable<T>(promise: Promise<T>, signal: AbortSignal): Promise<T> {
  let abort!: () => void;
  const cancelled = new Promise<never>((_, reject) => {
    abort = () =>
      reject(
        signal.reason instanceof Error
          ? signal.reason
          : Object.assign(new Error("Memory operation cancelled"), { name: "AbortError" }),
      );
    signal.addEventListener("abort", abort, { once: true });
    if (signal.aborted) abort();
  });
  try {
    return await Promise.race([promise, cancelled]);
  } finally {
    signal.removeEventListener("abort", abort);
  }
}
