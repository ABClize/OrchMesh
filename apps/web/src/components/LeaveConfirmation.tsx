import { useLeaveConfirmation } from "@/lib/unsavedChanges";
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogDescription,
} from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
export function LeaveConfirmation() {
  const { pending, setPending } = useLeaveConfirmation();
  return (
    <Dialog
      open={!!pending}
      onOpenChange={(open) => {
        if (!open) setPending(null);
      }}
    >
      <DialogContent>
        <DialogHeader>
          <DialogTitle>有未保存的修改</DialogTitle>
          <DialogDescription>
            离开后，这些修改将丢失。你可以返回继续编辑并保存。
          </DialogDescription>
        </DialogHeader>
        <div className="flex justify-end gap-2">
          <Button variant="outline" onClick={() => setPending(null)}>
            继续编辑
          </Button>
          <Button
            variant="destructive"
            onClick={() => {
              setPending(null);
              pending?.();
            }}
          >
            放弃修改并离开
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}
