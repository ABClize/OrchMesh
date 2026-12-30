import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Trash2 } from "lucide-react";
import { platformRequest } from "@/lib/platform";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import {
  Card,
  CardHeader,
  CardTitle,
  CardDescription,
  CardContent,
} from "@/components/ui/card";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { LoadingNotice } from "@/components/loading-notice";
import { DeleteSkillDialog } from "./DeleteSkillDialog";
import { skillDescription, skillTitle } from "./catalog";

export type InstalledSkill = {
  id: string;
  name: string;
  description: string;
  revision: string | null;
  enabled: boolean;
  deleted: boolean;
  builtin?: boolean;
  installed_at: string;
  used_by: { id: string; name: string }[];
};

export function InstalledSkills({ onView }: { onView?: (id: string) => void }) {
  const list = useQuery({
    queryKey: ["skill-installations"],
    queryFn: ({ signal }) =>
      platformRequest<InstalledSkill[]>(
        "/skill-installations",
        "GET",
        undefined,
        signal,
      ),
  });
  const [removing, setRemoving] = useState<{
    skill: InstalledSkill;
    returnFocus: HTMLElement;
  } | null>(null);
  const [notice, setNotice] = useState("");

  return (
    <section className="flex flex-col gap-4" aria-label="我安装的技能">
      <div>
        <h2 className="text-base font-medium">我安装的</h2>
        <p className="mt-2 text-sm text-muted-foreground">
          系统内置技能始终可用；其他技能可从公共技能库添加或移除。
        </p>
      </div>
      {list.error && (
        <Alert variant="destructive">
          <AlertDescription>{list.error.message}</AlertDescription>
          <Button variant="outline" onClick={() => void list.refetch()}>
            重新读取
          </Button>
        </Alert>
      )}
      {notice && (
        <p role="status" className="text-sm text-muted-foreground">
          {notice}
        </p>
      )}
      {list.isPending ? (
        <LoadingNotice label="正在读取已安装技能…" />
      ) : !list.error && !list.data?.length ? (
        <p className="text-sm text-muted-foreground">
          还没有安装公共技能，可在“公共技能”页添加。
        </p>
      ) : (
        <div className="grid gap-4 sm:grid-cols-2">
          {list.data?.map((item) => (
            <Card key={item.id}>
              <CardHeader>
                <CardTitle className="flex flex-wrap items-center gap-2">
                  <span className="min-w-0 break-words">
                    {skillTitle(item)}
                  </span>
                  <Badge variant="outline">
                    {item.builtin
                      ? "系统内置"
                      : item.deleted
                        ? "公共版本已删除"
                        : item.enabled
                          ? "已添加"
                          : "已停用"}
                  </Badge>
                </CardTitle>
                <CardDescription className="line-clamp-3">
                  {skillDescription(item)}
                </CardDescription>
              </CardHeader>
              <CardContent className="mt-auto flex flex-col gap-3">
                {!!item.used_by.length && (
                  <p className="text-xs text-muted-foreground">
                    仍有 {item.used_by.length} 个智能体绑定
                  </p>
                )}
                <div className="flex flex-wrap gap-2">
                  {onView && (
                    <Button
                      variant="outline"
                      disabled={!!removing || item.deleted}
                      onClick={() => onView(item.id)}
                    >
                      查看
                    </Button>
                  )}
                  {!item.builtin && (
                    <Button
                      variant="destructive"
                      disabled={!!removing}
                      onClick={(event) => {
                        setNotice("");
                        setRemoving({
                          skill: item,
                          returnFocus: event.currentTarget,
                        });
                      }}
                    >
                      <Trash2 data-icon="inline-start" />
                      移除
                    </Button>
                  )}
                </div>
              </CardContent>
            </Card>
          ))}
        </div>
      )}
      {removing && (
        <DeleteSkillDialog
          target={{ kind: "installation", skill: removing.skill }}
          returnFocus={removing.returnFocus}
          onClose={() => setRemoving(null)}
          onDeleted={() => {
            setNotice(
              `已从我的技能移除 ${removing.skill.name}，公共版本和已有绑定均保留。`,
            );
            setRemoving(null);
          }}
        />
      )}
    </section>
  );
}
