import { zodResolver } from "@hookform/resolvers/zod";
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
    <div className="grid min-h-screen lg:grid-cols-2">
      <div className="bg-primary text-primary-foreground relative hidden flex-col justify-between p-10 lg:flex">
        <div className="flex items-center gap-2.5">
          <div className="bg-primary-foreground/15 flex size-8 items-center justify-center rounded-md font-bold">
            A
          </div>
          <span className="text-lg font-semibold tracking-tight">AssetFlow</span>
        </div>
        <div className="space-y-3">
          <p className="max-w-md text-3xl leading-tight font-semibold tracking-tight">
            Every asset and every request, accounted for.
          </p>
          <p className="text-primary-foreground/75 max-w-md text-sm">
            Track hardware and licences through their lifecycle, resolve service requests inside
            their SLAs, and keep an audit trail you can verify.
          </p>
        </div>
        <p className="text-primary-foreground/60 text-xs">
          IT asset and service request management
        </p>
      </div>
      <div className="flex items-center justify-center p-6">
        <form onSubmit={onSubmit} className="w-full max-w-sm space-y-6" noValidate>
          <div className="space-y-1.5">
            <h1 className="text-2xl font-semibold tracking-tight">Sign in</h1>
            <p className="text-muted-foreground text-sm">
              Use the account your administrator created.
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
              {...form.register("tenant")}
            />
          </Field>
          <Field label="Email" htmlFor="email" error={form.formState.errors.email?.message}>
            <Input id="email" type="email" autoComplete="username" {...form.register("email")} />
          </Field>
          <Field
            label="Password"
            htmlFor="password"
            error={form.formState.errors.password?.message}
          >
            <Input
              id="password"
              type="password"
              autoComplete="current-password"
              {...form.register("password")}
            />
          </Field>
          <Button type="submit" className="w-full" disabled={form.formState.isSubmitting}>
            {form.formState.isSubmitting ? "Signing in…" : "Sign in"}
          </Button>
        </form>
      </div>
    </div>
  );
}
