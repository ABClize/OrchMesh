import { Component, type ReactNode } from "react";
import { Button } from "@/components/ui/button";
export class PageErrorBoundary extends Component<
  { children: ReactNode },
  { failed: boolean }
> {
  state = { failed: false };
  static getDerivedStateFromError() {
    return { failed: true };
  }
  render() {
    return this.state.failed ? (
      <section
        role="alert"
        className="m-6 flex flex-col items-start gap-3 rounded-lg border p-6"
      >
        <h2 className="font-medium">页面加载失败</h2>
        <p className="text-sm text-muted-foreground">
          页面可能已更新，或网络连接中断。请刷新后重试。
        </p>
        <Button onClick={() => window.location.reload()}>刷新页面</Button>
      </section>
    ) : (
      this.props.children
    );
  }
}
