import type { ReactNode } from "react";
import { EntityIcon, type EntityKind } from "@/components/entity-icon";
import {
  Empty,
  EmptyHeader,
  EmptyMedia,
  EmptyTitle,
  EmptyDescription,
} from "@/components/ui/empty";

export function ResourceEmpty({
  kind,
  title,
  description,
  action,
}: {
  kind: EntityKind;
  title: string;
  description: string;
  action?: ReactNode;
}) {
  return (
    <Empty className="resource-empty">
      <EmptyHeader>
        <EmptyMedia variant="icon">
          <EntityIcon kind={kind} />
        </EmptyMedia>
        <EmptyTitle>{title}</EmptyTitle>
        <EmptyDescription>{description}</EmptyDescription>
      </EmptyHeader>
      {action}
    </Empty>
  );
}
