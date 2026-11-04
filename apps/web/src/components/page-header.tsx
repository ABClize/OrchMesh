import type { ReactNode } from "react";
import { EntityIcon, type EntityKind } from "@/components/entity-icon";

export function PageHeader({
  kind,
  title,
  description,
  actions,
}: {
  kind: EntityKind;
  title: string;
  description?: ReactNode;
  actions?: ReactNode;
}) {
  return (
    <header
      data-slot="page-header"
      className="flex flex-wrap items-start justify-between gap-3"
    >
      <div className="min-w-0">
        <h1 className="flex items-center gap-2 text-xl font-medium">
          <EntityIcon kind={kind} />
          {title}
        </h1>
        {description && (
          <p className="mt-2 text-sm text-muted-foreground">{description}</p>
        )}
      </div>
      {actions && (
        <div className="flex shrink-0 flex-wrap items-center gap-2">
          {actions}
        </div>
      )}
    </header>
  );
}
