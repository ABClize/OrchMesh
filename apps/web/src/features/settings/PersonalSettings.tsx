import { ThemeToggle } from "@/features/workspace/ThemeToggle";
import {
  ArchivedConversations,
  type ArchivedConversationsProps,
} from "@/features/conversations/ArchivedConversations";
import { Tabs, TabsList, TabsTrigger, TabsContent } from "@/components/ui/tabs";

export type SettingsSection = "general" | "archived";

export function PersonalSettings({
  section,
  onSectionChange,
  ...archiveProps
}: ArchivedConversationsProps & {
  section: SettingsSection;
  onSectionChange: (section: SettingsSection) => void;
}) {
  return (
    <div className="platform-page flex-1">
      <div className="mx-auto flex w-full max-w-4xl flex-col gap-6">
        <h1 className="text-xl font-semibold">设置</h1>
        <Tabs
          value={section}
          onValueChange={(value) =>
            onSectionChange(value === "archived" ? "archived" : "general")
          }
        >
          <TabsList aria-label="设置分类">
            <TabsTrigger value="general">常规</TabsTrigger>
            <TabsTrigger value="archived">已归档对话</TabsTrigger>
          </TabsList>
          <TabsContent value="general" className="pt-4">
            <div className="flex items-center justify-between border-b pb-5">
              <div>
                <h2 className="font-medium">外观</h2>
                <p className="mt-1 text-sm text-muted-foreground">
                  切换浅色或深色主题，自动保存。
                </p>
              </div>
              <ThemeToggle />
            </div>
          </TabsContent>
          <TabsContent value="archived" className="pt-4">
            <ArchivedConversations {...archiveProps} />
          </TabsContent>
        </Tabs>
      </div>
    </div>
  );
}
