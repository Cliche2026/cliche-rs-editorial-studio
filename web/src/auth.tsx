import { createContext, useContext } from "react";
export type User = { id: string; email: string; name: string; role: string; locale: string; totp_enabled: boolean; permissions: string[] };
export const UserCtx = createContext<User | null>(null);
export const useUser = () => useContext(UserCtx)!;
export const can = (u: User | null, p: string) => !!u && u.permissions.includes(p);
