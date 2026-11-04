import type { ReactNode } from "react";
import { PageHeader } from "@/components/page-header";
import { TabsContent } from "@/components/ui/tabs";

export function SkillPage({
  title,
  description,
  actions,
  navigation,
  tab,
  children,
}: {
  title: string;
  description?: string;
  actions?: ReactNode;
  navigation?: ReactNode;
  tab: "published" | "mine" | "review";
  children: ReactNode;
}) {
  return (
    <section className="h-full overflow-y-auto p-6">
      <div className="mx-auto flex max-w-5xl flex-col gap-5">
        <PageHeader
          kind="skill"
          title={title}
          description={description}
          actions={actions}
        />
        {navigation}
        {navigation ? (
          <TabsContent value={tab} className="flex flex-col gap-5">
            {children}
          </TabsContent>
        ) : (
          <div className="flex flex-col gap-5">{children}</div>
        )}
      </div>
    </section>
  );
}
