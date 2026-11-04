import { ArrowLeft } from "lucide-react";
import { Button } from "@/components/ui/button";

export function BackButton({
  children,
  onClick,
  disabled,
  size = "default",
}: {
  children: string;
  onClick: () => void;
  disabled?: boolean;
  size?: "default" | "sm";
}) {
  return (
    <Button
      type="button"
      variant="ghost"
      size={size === "sm" ? "icon-sm" : "icon"}
      aria-label={children}
      disabled={disabled}
      onClick={onClick}
    >
      <ArrowLeft aria-hidden="true" />
    </Button>
  );
}
