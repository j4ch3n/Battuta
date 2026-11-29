// shortcut: TypeScript 5.9 ships no Temporal lib; declares only the members this package uses. Remove once TypeScript provides it.
declare namespace Temporal {
  interface ZonedDateTime {
    readonly epochMilliseconds: number;
  }
  interface PlainDateTime {
    toZonedDateTime(
      timeZone: string,
      options?: { disambiguation?: "compatible" | "earlier" | "later" | "reject" },
    ): ZonedDateTime;
  }
  const PlainDateTime: {
    from(
      fields: { year: number; month: number; day: number; hour: number; minute: number },
      options?: { overflow?: "constrain" | "reject" },
    ): PlainDateTime;
  };
  interface Instant {
    readonly epochMilliseconds: number;
  }
  const Instant: { from(text: string): Instant };
}
