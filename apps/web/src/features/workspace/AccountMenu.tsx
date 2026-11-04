import { ChevronsUpDown, LogOut, Settings2, ShieldUser } from "lucide-react";
import { EntityIcon } from "@/components/entity-icon";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuTrigger,
  DropdownMenuContent,
  DropdownMenuGroup,
  DropdownMenuLabel,
  DropdownMenuItem,
  DropdownMenuSeparator,
} from "@/components/ui/dropdown-menu";

export function AccountMenu({
  email,
  isAdmin,
  onSettings,
  onAdmin,
  onLogout,
}: {
  email: string;
  isAdmin: boolean;
  onSettings: () => void;
  onAdmin: () => void;
  onLogout: () => void;
}) {
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button
          variant="ghost"
          className="account-trigger"
          aria-label="账户菜单"
        >
          <span className="account-avatar">
            <EntityIcon kind="user" />
          </span>
          <span className="flex flex-1 flex-col items-start gap-0.5">
            <span>{email.split("@")[0]}</span>
            <span className="text-xs text-muted-foreground">
              {isAdmin ? "管理员" : "个人账户"}
            </span>
          </span>
          <ChevronsUpDown />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent
        side="top"
        align="start"
        className="w-64"
        aria-label="账户菜单"
      >
        <DropdownMenuGroup>
          <DropdownMenuLabel className="truncate px-2 py-2">
            {email}
          </DropdownMenuLabel>
        </DropdownMenuGroup>
        <DropdownMenuSeparator />
        <DropdownMenuGroup>
          <DropdownMenuItem className="min-h-9 px-2" onSelect={onSettings}>
            <Settings2 data-icon="inline-start" />
            设置
          </DropdownMenuItem>
          {isAdmin && (
            <DropdownMenuItem className="min-h-9 px-2" onSelect={onAdmin}>
              <ShieldUser data-icon="inline-start" />
              管理后台
            </DropdownMenuItem>
          )}
        </DropdownMenuGroup>
        <DropdownMenuSeparator />
        <DropdownMenuGroup>
          <DropdownMenuItem className="min-h-9 px-2" onSelect={onLogout}>
            <LogOut data-icon="inline-start" />
            退出登录
          </DropdownMenuItem>
        </DropdownMenuGroup>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
