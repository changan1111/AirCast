import { createContext, ReactNode, useCallback, useContext, useEffect, useState } from "react";
import { api, setCsrf, setUnauthorizedHandler, User } from "./api";

interface Ctx { user: User | null; loading: boolean; login: (u: string, p: string) => Promise<void>; logout: () => Promise<void> }
const AuthCtx = createContext<Ctx>(null as unknown as Ctx);
export const useAuth = () => useContext(AuthCtx);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null>(null);
  const [loading, setLoading] = useState(true);
  useEffect(() => {
    setUnauthorizedHandler(() => setUser(null));
    api<{ user: User; csrf_token: string }>("GET", "/api/auth/me")
      .then((r) => { setCsrf(r.csrf_token); setUser(r.user); })
      .catch(() => setUser(null))
      .finally(() => setLoading(false));
  }, []);
  const login = useCallback(async (username: string, password: string) => {
    const r = await api<{ user: User; csrf_token: string }>("POST", "/api/auth/login", { username, password });
    setCsrf(r.csrf_token);
    setUser(r.user);
  }, []);
  const logout = useCallback(async () => {
    try { await api("POST", "/api/auth/logout"); } catch { /* ignore */ }
    setUser(null);
  }, []);
  return <AuthCtx.Provider value={{ user, loading, login, logout }}>{children}</AuthCtx.Provider>;
}
