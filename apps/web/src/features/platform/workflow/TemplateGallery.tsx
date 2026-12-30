import { useState } from "react";
import {
  ArrowUpRight,
  Bot,
  ClipboardCheck,
  Calculator,
  GitBranch,
  LayoutTemplate,
  Plug,
  Users,
} from "lucide-react";
import {
  Dialog,
  DialogHeader,
  DialogContent,
  DialogDescription,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { starters, type Starter } from "./templates";

const icons = {
  assistant: Bot,
  approval: ClipboardCheck,
  quote: Calculator,
  alert: GitBranch,
  review: Users,
  receipt: Plug,
};

export function TemplateGallery({
  busy,
  onPick,
}: {
  busy: boolean;
  onPick: (key: Starter) => void;
}) {
  const [open, setOpen] = useState(false);
  const [term, search] = useState("");
  const entries = starters.filter((entry) =>
    [entry.name, entry.description, entry.setup]
      .join(" ")
      .toLowerCase()
      .includes(term.trim().toLowerCase()),
  );
  return (
    <Dialog
      open={open}
      onOpenChange={(v) => {
        setOpen(v);
        search("");
      }}
    >
      <DialogTrigger asChild>
        <Button size="sm" variant="outline" disabled={busy}>
          <LayoutTemplate />
          模板库
        </Button>
      </DialogTrigger>
      <DialogContent className="max-h-[88dvh] overflow-y-auto sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle>工作流模板库</DialogTitle>
          <DialogDescription>
            选择模板创建个人草稿。需要助手或工具的模板，请在画布里绑定自己的资源。
          </DialogDescription>
        </DialogHeader>
        <Input
          type="search"
          placeholder="搜索模板、用途或所需资源"
          aria-label="搜索模板"
          value={term}
          onChange={(e) => search(e.target.value)}
        />
        <div className="grid gap-3 sm:grid-cols-2">
          {entries.map((entry) => {
            const Icon = icons[entry.key];
            return (
              <button
                type="button"
                key={entry.key}
                aria-label={"使用" + entry.name + "模板"}
                className="group flex flex-col gap-2 rounded-xl border p-4 text-left text-sm transition-colors hover:border-primary/50 hover:bg-muted/30 focus-visible:ring-2 focus-visible:ring-ring"
                disabled={busy}
                onClick={() => {
                  setOpen(false);
                  search("");
                  onPick(entry.key);
                }}
              >
                <span className="flex w-full items-center gap-2 font-medium">
                  <Icon size={17} className="text-primary" />
                  {entry.name}
                  <ArrowUpRight
                    size={15}
                    className="ml-auto text-muted-foreground group-hover:text-primary"
                  />
                </span>
                <span className="grow text-muted-foreground">
                  {entry.description}
                </span>
                <span className="rounded bg-muted px-2 py-1 text-xs">
                  {entry.setup}
                </span>
              </button>
            );
          })}
          {!entries.length && (
            <p className="col-span-full py-5 text-center text-sm text-muted-foreground">
              没有匹配的模板
            </p>
          )}
        </div>
      </DialogContent>
    </Dialog>
  );
}
