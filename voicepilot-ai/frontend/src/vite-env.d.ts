/// <reference types="vite/client" />

interface ImportMetaEnv {
  /** Full API URL in production (Vercel); unset locally to use the /api proxy. */
  readonly VITE_API_URL?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
