import { SignIn } from "./SignIn";

// Paint chips scattered behind the title; positions are fixed so the layout is the same on every visit.
const CHIPS = [
  {
    color: "var(--chili)",
    top: "8%",
    left: "-6%",
    width: "38%",
    rotate: -14,
    radius: "34px 60px 28px 48px",
  },
  {
    color: "var(--sunny)",
    top: "4%",
    left: "58%",
    width: "30%",
    rotate: 9,
    radius: "52px 28px 50px 30px",
  },
  {
    color: "var(--blazing)",
    top: "38%",
    left: "34%",
    width: "26%",
    rotate: -6,
    radius: "28px 44px 62px 26px",
  },
  {
    color: "var(--ocean)",
    top: "30%",
    left: "78%",
    width: "28%",
    rotate: 16,
    radius: "40px 26px 36px 58px",
  },
];

// Full-page sign-in: options on the left, the app's title over a paint-chip pattern on the right.
// On narrow screens the title panel sits on top.
export function SignInScreen({ title, subtitle }: { title: string; subtitle?: string }) {
  return (
    <div className="grid min-h-svh flex-1 lg:grid-cols-2">
      <section className="order-2 flex items-center justify-center px-6 py-16 lg:order-1">
        <div className="flex w-full max-w-sm flex-col items-center gap-8 text-center">
          <h2 className="text-3xl font-bold tracking-tight">Welcome</h2>
          <SignIn />
        </div>
      </section>
      <aside
        className="relative order-1 flex min-h-[38svh] overflow-hidden bg-paint text-ink lg:order-2 lg:min-h-svh"
        style={{
          backgroundImage:
            "radial-gradient(color-mix(in srgb, var(--ink) 14%, transparent) 1px, transparent 1px)",
          backgroundSize: "22px 22px",
        }}
      >
        {CHIPS.map((chip) => (
          <span
            key={chip.color + chip.top}
            aria-hidden="true"
            className="absolute aspect-[5/6] opacity-90"
            style={{
              top: chip.top,
              left: chip.left,
              width: chip.width,
              background: chip.color,
              borderRadius: chip.radius,
              transform: `rotate(${chip.rotate}deg)`,
            }}
          />
        ))}
        <div className="relative mt-auto w-full bg-gradient-to-t from-[var(--paint)] via-[color-mix(in_srgb,var(--paint)_70%,transparent)] to-transparent p-8 pt-24 lg:p-14 lg:pt-40">
          <h1 className="text-5xl font-black leading-[0.95] tracking-tight lg:text-7xl">{title}</h1>
          {subtitle ? <p className="mt-4 max-w-md text-lg opacity-80">{subtitle}</p> : null}
        </div>
      </aside>
    </div>
  );
}
