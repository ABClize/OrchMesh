import {
  createContext,
  useCallback,
  useContext,
  useId,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { BackButton } from "@/components/back-button";

type BackAction = {
  label: string;
  onClick: () => void;
  disabled?: boolean;
};
type Registration = BackAction & { id: string };
const PageBackContext = createContext<{
  active: Registration | null;
  register: (entry: Registration) => () => void;
} | null>(null);

export function PageBackProvider({ children }: { children: ReactNode }) {
  const [active, setActive] = useState<Registration | null>(null);
  const register = useCallback((entry: Registration) => {
    setActive(entry);
    return () =>
      setActive((current) => (current?.id === entry.id ? null : current));
  }, []);
  const value = useMemo(() => ({ active, register }), [active, register]);
  return <PageBackContext value={value}>{children}</PageBackContext>;
}

/** A detail supplies the shared header's action, with a standalone fallback. */
export function PageBack({
  children,
  onClick,
  disabled,
}: {
  children: string;
  onClick: () => void;
  disabled?: boolean;
}) {
  const register = useContext(PageBackContext)?.register;
  const id = useId();
  const action = useRef(onClick);
  useLayoutEffect(() => {
    action.current = onClick;
  }, [onClick]);
  useLayoutEffect(() => {
    if (!register) return;
    return register({
      id,
      label: children,
      disabled,
      onClick: () => action.current(),
    });
  }, [register, id, children, disabled]);
  return register ? null : (
    <BackButton onClick={onClick} disabled={disabled}>
      {children}
    </BackButton>
  );
}

export function PageBackButton({ onFallback }: { onFallback: () => void }) {
  const active = useContext(PageBackContext)?.active;
  return (
    <BackButton
      size="sm"
      disabled={active?.disabled}
      onClick={active?.onClick ?? onFallback}
    >
      {active?.label ?? "返回"}
    </BackButton>
  );
}
