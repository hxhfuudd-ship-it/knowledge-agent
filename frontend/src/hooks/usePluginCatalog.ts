import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ApiError, api } from "../api/client";
import type { PluginMarketplace, PluginSummary } from "../types";
import { getErrorMessage } from "../utils";

export type PluginMutation = "install" | "enable" | "disable" | "uninstall";

export function usePluginCatalog(active = true) {
  const [plugins, setPlugins] = useState<PluginSummary[]>([]);
  const [marketplaces, setMarketplaces] = useState<PluginMarketplace[]>([]);
  const [selectedName, setSelectedName] = useState<string | null>(null);
  const [selectedDetail, setSelectedDetail] = useState<PluginSummary | null>(null);
  const [loading, setLoading] = useState(false);
  const [detailLoading, setDetailLoading] = useState(false);
  const [busyKey, setBusyKey] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const mountedRef = useRef(true);

  useEffect(() => {
    // React StrictMode mounts effects twice in development. Reset the guard
    // during each setup so the second, real mount can publish API results.
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  const loadMarketplaces = useCallback(async () => {
    if (typeof api.listPluginMarketplaces !== "function") return [];
    try {
      return await api.listPluginMarketplaces();
    } catch (requestError) {
      // Marketplace management is optional in the first local release.  A
      // missing endpoint must produce an honest empty state, not fake data.
      if (requestError instanceof ApiError && requestError.status === 404) return [];
      return [];
    }
  }, []);

  const refresh = useCallback(async () => {
    if (!active) return;
    setLoading(true);
    setError(null);
    try {
      const [catalog, marketplaceCatalog] = await Promise.all([
        api.listPlugins(),
        loadMarketplaces(),
      ]);
      if (!mountedRef.current) return;
      setPlugins(catalog);
      setMarketplaces(marketplaceCatalog);
      setSelectedName((current) => current && catalog.some((plugin) => plugin.name === current) ? current : null);
      setSelectedDetail((current) => current && catalog.some((plugin) => plugin.name === current.name) ? current : null);
    } catch (requestError) {
      if (!mountedRef.current) return;
      setError(`无法加载插件：${getErrorMessage(requestError)}`);
    } finally {
      if (mountedRef.current) setLoading(false);
    }
  }, [active, loadMarketplaces]);

  useEffect(() => {
    if (active) void refresh();
  }, [active, refresh]);

  const selectPlugin = useCallback(async (plugin: PluginSummary) => {
    setSelectedName(plugin.name);
    setSelectedDetail(plugin);
    setDetailLoading(true);
    setError(null);
    try {
      const detail = await api.getPlugin(plugin.name);
      if (mountedRef.current) setSelectedDetail(detail);
    } catch (requestError) {
      if (mountedRef.current) {
        setError(`无法加载 ${plugin.displayName} 的详情：${getErrorMessage(requestError)}`);
      }
    } finally {
      if (mountedRef.current) setDetailLoading(false);
    }
  }, []);

  const runMutation = useCallback(async (
    key: string,
    mutation: PluginMutation,
    operation: () => Promise<PluginSummary | void>,
  ) => {
    setBusyKey(key);
    setError(null);
    try {
      const result = await operation();
      if (!mountedRef.current) return;
      if (result) {
        setSelectedName(result.name);
        setSelectedDetail(result);
      } else if (mutation === "uninstall") {
        setSelectedName(null);
        setSelectedDetail(null);
      }
      await refresh();
    } catch (requestError) {
      if (!mountedRef.current) return;
      const labels: Record<PluginMutation, string> = {
        install: "安装插件",
        enable: "启用插件",
        disable: "停用插件",
        uninstall: "卸载插件",
      };
      setError(`${labels[mutation]}失败：${getErrorMessage(requestError)}`);
      throw requestError;
    } finally {
      if (mountedRef.current) setBusyKey(null);
    }
  }, [refresh]);

  const selectedPlugin = useMemo(() => {
    if (selectedDetail?.name === selectedName) return selectedDetail;
    return plugins.find((plugin) => plugin.name === selectedName) || null;
  }, [plugins, selectedDetail, selectedName]);

  return {
    plugins,
    marketplaces,
    selectedPlugin,
    loading,
    detailLoading,
    busyKey,
    error,
    refresh,
    selectPlugin,
    closeDetail: () => {
      setSelectedName(null);
      setSelectedDetail(null);
    },
    install: (sourcePath: string) => runMutation(
      "install",
      "install",
      () => api.installPlugin(sourcePath),
    ),
    enable: (plugin: PluginSummary) => runMutation(
      `${plugin.name}:enable`,
      "enable",
      () => api.enablePlugin(plugin.name),
    ),
    disable: (plugin: PluginSummary) => runMutation(
      `${plugin.name}:disable`,
      "disable",
      () => api.disablePlugin(plugin.name),
    ),
    uninstall: (plugin: PluginSummary) => runMutation(
      `${plugin.name}:uninstall`,
      "uninstall",
      () => api.uninstallPlugin(plugin.name),
    ),
    clearError: () => setError(null),
  };
}
