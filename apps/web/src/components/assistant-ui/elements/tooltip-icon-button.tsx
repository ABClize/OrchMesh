"use client";

import { type ComponentPropsWithRef, forwardRef } from "react";
import { Slot } from "radix-ui";

import {
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

export type TooltipIconButtonProps = ComponentPropsWithRef<typeof Button> & {
  tooltip: string;
  showTooltip?: boolean;
  side?: "top" | "bottom" | "left" | "right";
};

export const TooltipIconButton = forwardRef<
  HTMLButtonElement,
  TooltipIconButtonProps
>(
  (
    {
      children,
      tooltip,
      showTooltip = true,
      side = "bottom",
      className,
      ...rest
    },
    ref,
  ) => {
    const button = (
      <Button
        variant="ghost"
        size="icon"
        {...rest}
        className={cn("aui-button-icon size-6 p-1 active:scale-90", className)}
        ref={ref}
      >
        <Slot.Slottable>{children}</Slot.Slottable>
        <span className="aui-sr-only sr-only">{tooltip}</span>
      </Button>
    );
    if (!showTooltip) return button;
    return (
      <TooltipProvider delayDuration={0}>
        <Tooltip>
          <TooltipTrigger asChild>{button}</TooltipTrigger>
          <TooltipContent side={side}>{tooltip}</TooltipContent>
        </Tooltip>
      </TooltipProvider>
    );
  },
);

TooltipIconButton.displayName = "TooltipIconButton";
