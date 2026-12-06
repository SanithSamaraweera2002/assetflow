import { zodResolver } from "@hookform/resolvers/zod";
import { Boxes, Eye, EyeOff, ScrollText, ShieldCheck, Timer } from "lucide-react";
import { useState } from "react";
import { useForm } from "react-hook-form";
import { Navigate, useNavigate } from "react-router-dom";
import { z } from "zod";
import { useAuth } from "@/auth/auth";
import { Field } from "@/components/field";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { ApiError } from "@/lib/api";

const schema = z.object({
  tenant: z.string().min(1, "Enter your organisation"),
  email: z.email("Enter a valid email address"),
  password: z.string().min(1, "Enter your password"),
});
type Values = z.infer<typeof schema>;

export function LoginPage() {
  const { user, signIn, booting } = useAuth();
  const navigate = useNavigate();
  const [problem, setProblem] = useState<string | null>(null);
  const [reveal, setReveal] = useState(false);
  const form = useForm<Values>({
    resolver: zodResolver(schema),
    defaultValues: { tenant: localStorage.getItem("af-tenant") ?? "", email: "", password: "" },
  });

  if (!booting && user) return <Navigate to="/" replace />;

  const onSubmit = form.handleSubmit(async (values) => {
    setProblem(null);
    try {
      await signIn(values.tenant, values.email, values.password);
      localStorage.setItem("af-tenant", values.tenant);
      navigate("/", { replace: true });
    } catch (e) {
      setProblem(
        e instanceof ApiError && e.status === 429
          ? "Too many attempts. Wait a minute and try again."
          : e instanceof ApiError && e.status === 401
            ? "Those details don't match an active account."
            : "Could not sign in. Please try again.",
      );
    }
  });

  return (
    <div className="grid min-h-screen lg:grid-cols-[1.1fr_1fr]">
      <BrandPanel />
      <div className="flex flex-col items-center justify-center p-6 sm:p-10">
        <div className="mb-10 flex items-center gap-2.5 lg:hidden">
          <Logo />
          <span className="text-lg font-semibold tracking-tight">AssetFlow</span>
        </div>
        <form onSubmit={onSubmit} className="w-full max-w-sm space-y-6" noValidate>
          <div className="space-y-1.5">
            <h1 className="text-3xl font-semibold tracking-tight">Welcome back</h1>
            <p className="text-muted-foreground text-sm">
              Sign in with the account your administrator created.
            </p>
          </div>
          {problem && (
            <div
              role="alert"
              className="border-destructive/30 bg-destructive/10 text-destructive rounded-md border px-3 py-2 text-sm"
            >
              {problem}
            </div>
          )}
          <Field
            label="Organisation"
            htmlFor="tenant"
            error={form.formState.errors.tenant?.message}
          >
            <Input
              id="tenant"
              autoComplete="organization"
              placeholder="acme"
              className="h-10"
              {...form.register("tenant")}
            />
          </Field>
          <Field label="Email" htmlFor="email" error={form.formState.errors.email?.message}>
            <Input
              id="email"
              type="email"
              autoComplete="username"
              placeholder="you@company.com"
              className="h-10"
              {...form.register("email")}
            />
          </Field>
          <Field
            label="Password"
            htmlFor="password"
            error={form.formState.errors.password?.message}
          >
            <div className="relative">
              <Input
                id="password"
                type={reveal ? "text" : "password"}
                autoComplete="current-password"
                className="h-10 pr-10"
                {...form.register("password")}
              />
              <button
                type="button"
                onClick={() => setReveal((v) => !v)}
                aria-label={reveal ? "Hide the password" : "Show the password"}
                className="text-muted-foreground hover:text-foreground absolute inset-y-0 right-0 flex w-10 items-center justify-center rounded-r-md"
              >
                {reveal ? <EyeOff className="size-4" /> : <Eye className="size-4" />}
              </button>
            </div>
          </Field>
          <Button type="submit" className="h-10 w-full" disabled={form.formState.isSubmitting}>
            {form.formState.isSubmitting ? "Signing in…" : "Sign in"}
          </Button>
          <p className="text-muted-foreground flex items-center justify-center gap-1.5 text-xs">
            <ShieldCheck className="size-3.5" />
            Sessions are encrypted and every action is written to a verifiable audit log.
          </p>
        </form>
      </div>
    </div>
  );
}

function Logo() {
  return (
    <div className="bg-primary text-primary-foreground flex size-8 items-center justify-center rounded-lg text-sm font-bold shadow-sm">
      A
    </div>
  );
}

const FEATURES = [
  {
    icon: Boxes,
    title: "Asset lifecycle",
    text: "Hardware and licences from purchase to retirement.",
  },
  {
    icon: Timer,
    title: "SLA-aware requests",
    text: "Tickets with clocks, pauses and breach alerts.",
  },
  {
    icon: ScrollText,
    title: "Verifiable audit trail",
    text: "A hash-chained log you can prove untouched.",
  },
];

function BrandPanel() {
  return (
    <div
      className="relative hidden flex-col justify-between overflow-hidden p-12 text-white lg:flex"
      style={{
        backgroundColor: "oklch(0.2 0.07 277)",
        backgroundImage:
          "radial-gradient(60% 50% at 15% 10%, oklch(0.5 0.22 277 / 0.55), transparent 70%), radial-gradient(50% 45% at 90% 85%, oklch(0.55 0.2 305 / 0.4), transparent 70%)",
      }}
    >
      <div
        aria-hidden
        className="pointer-events-none absolute inset-0 opacity-[0.12]"
        style={{
          backgroundImage:
            "linear-gradient(white 1px, transparent 1px), linear-gradient(90deg, white 1px, transparent 1px)",
          backgroundSize: "44px 44px",
          maskImage: "radial-gradient(70% 70% at 40% 40%, black, transparent)",
        }}
      />
      <div className="relative flex items-center gap-2.5">
        <div className="flex size-9 items-center justify-center rounded-lg bg-white/15 font-bold ring-1 ring-white/25">
          A
        </div>
        <span className="text-lg font-semibold tracking-tight">AssetFlow</span>
      </div>

      <div className="relative space-y-8">
        <div className="space-y-4">
          <h2 className="max-w-lg text-4xl leading-[1.1] font-semibold tracking-tight">
            Every asset and every request, accounted for.
          </h2>
          <p className="max-w-md text-base text-white/70">
            One place to track what you own, resolve what people ask for, and prove what happened.
          </p>
        </div>

        <ul className="max-w-md space-y-4">
          {FEATURES.map(({ icon: Icon, title, text }) => (
            <li key={title} className="flex gap-3.5">
              <span className="flex size-9 shrink-0 items-center justify-center rounded-lg bg-white/10 ring-1 ring-white/15">
                <Icon className="size-4.5" />
              </span>
              <span>
                <span className="block text-sm font-medium">{title}</span>
                <span className="block text-sm text-white/65">{text}</span>
              </span>
            </li>
          ))}
        </ul>

        <div
          aria-hidden
          className="max-w-md rounded-xl bg-white/[0.07] p-4 ring-1 ring-white/15 backdrop-blur"
        >
          <div className="flex items-center justify-between text-xs text-white/60">
            <span>TKT-1042 · Laptop will not boot</span>
            <span className="rounded-full bg-amber-400/20 px-2 py-0.5 text-amber-200">
              Due in 1h 20m
            </span>
          </div>
          <div className="mt-3 h-1.5 overflow-hidden rounded-full bg-white/10">
            <div className="h-full w-[72%] rounded-full bg-gradient-to-r from-indigo-300 to-violet-300" />
          </div>
          <div className="mt-3 grid grid-cols-3 gap-3 text-center">
            {[
              ["128", "Assets in use"],
              ["14", "Open tickets"],
              ["99.2%", "SLA met"],
            ].map(([value, label]) => (
              <div key={label} className="rounded-lg bg-white/5 py-2">
                <div className="text-lg font-semibold">{value}</div>
                <div className="text-[11px] text-white/55">{label}</div>
              </div>
            ))}
          </div>
        </div>
      </div>

      <p className="relative text-xs text-white/50">IT asset and service request management</p>
    </div>
  );
}
