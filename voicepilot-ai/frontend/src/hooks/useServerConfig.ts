import { useEffect, useState } from "react";
import { api } from "../services/api";
import type { ServerConfig } from "../services/api";

// One request per page load, shared by every component that asks.
let cached: Promise<ServerConfig | null> | null = null;

function loadConfig(): Promise<ServerConfig | null> {
  cached ??= api.getConfig().catch(() => {
    cached = null; // let a later mount try again
    return null;
  });
  return cached;
}

/** Public feature flags from GET /config; null until loaded or if it failed. */
export function useServerConfig(): ServerConfig | null {
  const [config, setConfig] = useState<ServerConfig | null>(null);
  useEffect(() => {
    let alive = true;
    void loadConfig().then((c) => alive && setConfig(c));
    return () => {
      alive = false;
    };
  }, []);
  return config;
}

/** True when the logged-in user is the public read-only demo account. */
export function useIsDemo(email: string | null): boolean {
  const config = useServerConfig();
  return Boolean(email && config?.demo && email.toLowerCase() === config.demo.email.toLowerCase());
}
