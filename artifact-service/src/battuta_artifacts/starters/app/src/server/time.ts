import { createServerFn } from "@tanstack/react-start";

// Example server function: it returns the server time and stores nothing.
export const getServerTime = createServerFn({ method: "GET" }).handler(() =>
  new Date().toISOString(),
);
