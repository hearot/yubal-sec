/* oxlint-disable react/only-export-components */
import {
  getAuthStatus,
  logout as logoutApi,
  type AuthStatus,
} from "@/api/auth";
import { onLoginRequired } from "@/api/client";
import { Spinner } from "@heroui/react";
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useState,
  type ReactNode,
} from "react";
import { LoginPage } from "./login-page";

type AuthContextValue = {
  /** False when the server runs with YUBAL_AUTH=off: there is no login. */
  authEnabled: boolean;
  logout: () => Promise<void>;
  /** Ask the server again who we are (after a stream of events broke). */
  recheck: () => Promise<void>;
};

const AuthContext = createContext<AuthContextValue | null>(null);

/**
 * Shows the application only to who may use it, and the login page
 * otherwise. Nothing below it is mounted before that is known, so that no
 * request is made that the server would refuse.
 */
export function AuthGate({ children }: { children: ReactNode }) {
  // undefined: not asked yet. null: the server did not answer.
  const [status, setStatus] = useState<AuthStatus | null | undefined>(
    undefined,
  );

  const apply = useCallback((next: AuthStatus | null) => {
    // An unreachable server is no reason to throw a logged-in user out:
    // the pages have their own "offline" states.
    setStatus((current) => (next === null && current ? current : next));
  }, []);

  const recheck = useCallback(async () => {
    apply(await getAuthStatus());
  }, [apply]);

  useEffect(() => {
    let mounted = true;
    getAuthStatus().then((next) => {
      if (mounted) apply(next);
    });
    return () => {
      mounted = false;
    };
  }, [apply]);

  useEffect(
    () =>
      onLoginRequired(() =>
        setStatus((current) =>
          current
            ? { ...current, authenticated: false, method: null }
            : current,
        ),
      ),
    [],
  );

  const logout = useCallback(async () => {
    await logoutApi();
    await recheck();
  }, [recheck]);

  if (status === undefined) {
    return (
      <div className="flex min-h-screen items-center justify-center">
        <Spinner size="lg" />
      </div>
    );
  }

  if (status === null || !status.authenticated) {
    return <LoginPage status={status} onLoggedIn={recheck} onRetry={recheck} />;
  }

  return (
    <AuthContext.Provider
      value={{ authEnabled: status.auth_enabled, logout, recheck }}
    >
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth(): AuthContextValue {
  const context = useContext(AuthContext);
  if (!context) {
    throw new Error("useAuth must be used within an AuthGate");
  }
  return context;
}
