/// <reference types="vite/client" />

interface Window {
  knowledgeAgentDesktop?: {
    getBackendBaseUrl: () => Promise<string>;
    selectPluginSource?: (kind: "directory" | "zip") => Promise<string | null>;
    selectProjectFolder?: () => Promise<string | null>;
    revealProjectFolder?: (rootPath: string) => Promise<boolean>;
    onBackendStatus?: (listener: (status: "ready" | "starting" | "error" | "stopped") => void) => () => void;
  };
}
