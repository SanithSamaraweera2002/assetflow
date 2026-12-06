import type { LucideIcon } from "lucide-react";
import { Card } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";

export function StatCard({
  label,
  value,
  hint,
  icon: Icon,
  loading,
}: {
  label: string;
  value: string | number;
  hint?: string;
  icon: LucideIcon;
  loading?: boolean;
}) {
  return (
    <Card className="gap-2 px-5 py-4">
      <div className="text-muted-foreground flex items-center justify-between text-sm">
        {label}
        <Icon className="size-4" />
      </div>
      {loading ? (
        <Skeleton className="h-8 w-24" />
      ) : (
        <div className="text-2xl font-semibold tracking-tight tabular-nums">{value}</div>
      )}
      {hint && <p className="text-muted-foreground text-xs">{hint}</p>}
    </Card>
  );
}
