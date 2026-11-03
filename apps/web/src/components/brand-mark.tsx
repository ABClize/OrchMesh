import { cn } from "@/lib/utils";

/** Decorative mark: pair with the OrchMesh name or an accessible label. */
export function BrandMark({ className }: { className?: string }) {
  return (
    <img
      src="/brand/orchmesh-mark.svg"
      width={32}
      height={32}
      alt=""
      aria-hidden="true"
      className={cn("size-8 shrink-0 object-contain", className)}
      draggable={false}
    />
  );
}
