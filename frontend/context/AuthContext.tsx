'use client';

import React, { createContext, useCallback, useContext, useEffect, useState } from 'react';
import { useRouter } from 'next/navigation';
import { ApiError, apiRequest, tokenStore, type TokenPair } from '@/lib/apiClient';
import type { CurrentUser } from '@/types';

interface AuthContextType {
  user: CurrentUser | null;
  isLoading: boolean;
  login: (email: string, password: string) => Promise<void>;
  register: (name: string, email: string, password: string) => Promise<void>;
  logout: () => void;
}

const AuthContext = createContext<AuthContextType | undefined>(undefined);

async function fetchCurrentUser(): Promise<CurrentUser | null> {
  try {
    return await apiRequest<CurrentUser>('/api/v1/auth/me');
  } catch (error) {
    if (error instanceof ApiError && error.status === 401) tokenStore.clear();
    return null;
  }
}

/**
 * Phase 0: the identity always comes from the backend (`/api/v1/auth/me`).
 * Previously the frontend invented a "Demo User" unless a build flag was set,
 * called non-existent endpoints (`/api/auth/*`) and stored the token under a
 * key the API clients never read, so login could not work with auth enabled.
 * When the backend runs with auth disabled (development), `/me` returns its
 * development user, which is shown as such.
 */
export const AuthProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const [user, setUser] = useState<CurrentUser | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const router = useRouter();

  const loadUser = useCallback(async () => {
    try {
      const me = await fetchCurrentUser();
      setUser(me);
    } finally {
      setIsLoading(false);
    }
  }, []);

  useEffect(() => {
    let cancelled = false;
    fetchCurrentUser()
      .then((me) => {
        if (!cancelled) setUser(me);
      })
      .finally(() => {
        if (!cancelled) setIsLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const login = useCallback(
    async (email: string, password: string) => {
      const tokens = await apiRequest<TokenPair>('/api/v1/auth/login', {
        method: 'POST',
        anonymous: true,
        body: new URLSearchParams({ username: email, password }),
      });
      tokenStore.set(tokens);
      setIsLoading(true);
      await loadUser();
    },
    [loadUser],
  );

  const register = useCallback(
    async (name: string, email: string, password: string) => {
      await apiRequest('/api/v1/auth/register', { method: 'POST', anonymous: true, body: { name, email, password } });
      await login(email, password);
    },
    [login],
  );

  const logout = useCallback(() => {
    tokenStore.clear();
    setUser(null);
    router.push('/login');
  }, [router]);

  return (
    <AuthContext.Provider value={{ user, isLoading, login, register, logout }}>{children}</AuthContext.Provider>
  );
};

export const useAuth = () => {
  const context = useContext(AuthContext);
  if (context === undefined) {
    throw new Error('useAuth must be used within an AuthProvider');
  }
  return context;
};
