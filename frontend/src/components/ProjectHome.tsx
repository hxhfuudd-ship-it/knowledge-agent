import { useEffect, useMemo, useState } from "react";
import {
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  ChevronDown,
  Database,
  FileWarning,
  Files,
  FolderOpen,
  FolderSearch,
  FolderX,
  KeyRound,
  Link2,
  LoaderCircle,
  Plus,
  RefreshCw,
  Rows3,
  Table2,
} from "lucide-react";
import type { Project, ProjectCatalog, ProjectCatalogTable } from "../types";
import { cn, formatCount, formatFileSize, projectStatusLabel } from "../utils";

interface ProjectHomeProps {
  project: Project;
  catalog: ProjectCatalog | null;
  loading?: boolean;
  busy?: boolean;
  onNewTask: () => void;
  onRescan: () => void;
  onReveal: () => void;
  onRelocate: () => void;
}

function displayCell(value: unknown) {
  if (value === null || value === undefined) return "—";
  if (typeof value === "object") {
    try {
      return JSON.stringify(value);
    } catch {
      return String(value);
    }
  }
  return String(value);
}

function formatPercent(value?: number) {
  if (value === undefined) return "—";
  return `${(value * 100).toFixed(value >= 0.1 ? 1 : 2)}%`;
}

function ProjectStatusIcon({ status }: { status: Project["scanStatus"] }) {
  if (status === "scanning") return <LoaderCircle className="is-spinning" size={17} />;
  if (status === "ready") return <CheckCircle2 size={17} />;
  if (status === "ready_with_warnings" || status === "stale") return <AlertTriangle size={17} />;
  if (status === "missing") return <FolderX size={17} />;
  if (status === "error") return <FileWarning size={17} />;
  return <FolderSearch size={17} />;
}

function TableDetail({ table }: { table: ProjectCatalogTable }) {
  return (
    <div className="project-table-detail">
      <div className="project-table-detail__columns">
        <div className="project-table-detail__heading">
          <strong>字段</strong>
          {table.primaryKeyCandidates.length > 0 && (
            <span><KeyRound size={12} /> 候选主键：{table.primaryKeyCandidates.join("、")}</span>
          )}
        </div>
        <div className="project-columns-table" role="table" aria-label={`${table.name} 字段`}>
          <div className="project-columns-table__row project-columns-table__row--header" role="row">
            <span role="columnheader">名称</span>
            <span role="columnheader">类型</span>
            <span role="columnheader">空值率</span>
            <span role="columnheader">近似唯一值</span>
          </div>
          {table.columns.map((column) => (
            <div className="project-columns-table__row" role="row" key={`${table.name}-${column.sqlName}`}>
              <span role="cell" title={column.sourceName}>{column.sourceName}</span>
              <span role="cell">{column.type}</span>
              <span role="cell">{formatPercent(column.nullRate)}</span>
              <span role="cell">{column.approximateDistinctCount === undefined ? "—" : formatCount(column.approximateDistinctCount)}</span>
            </div>
          ))}
        </div>
      </div>

      {table.preview && table.preview.rows.length > 0 && (
        <div className="project-table-preview">
          <strong>数据预览</strong>
          <div className="project-table-preview__scroll">
            <table>
              <thead>
                <tr>{table.preview.columns.map((column) => <th key={column}>{column}</th>)}</tr>
              </thead>
              <tbody>
                {table.preview.rows.slice(0, 8).map((row, rowIndex) => (
                  <tr key={`${table.name}-preview-${rowIndex}`}>
                    {row.map((cell, cellIndex) => (
                      <td key={`${table.name}-${rowIndex}-${cellIndex}`} title={displayCell(cell)}>{displayCell(cell)}</td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  );
}

export function ProjectHome({
  project,
  catalog,
  loading = false,
  busy = false,
  onNewTask,
  onRescan,
  onReveal,
  onRelocate,
}: ProjectHomeProps) {
  const [openTableName, setOpenTableName] = useState<string | null>(null);
  const tables = catalog?.tables || [];
  const failedFiles = useMemo(
    () => (catalog?.files || []).filter((file) => file.importStatus === "failed" || file.importStatus === "warning"),
    [catalog],
  );

  useEffect(() => {
    if (openTableName && !tables.some((table) => table.name === openTableName)) setOpenTableName(null);
  }, [openTableName, tables]);

  const showBlockingState = !catalog && (loading || project.scanStatus === "scanning");
  const showEmptyState = !loading && (project.scanStatus === "empty" || (!tables.length && !project.lastError));

  return (
    <section className="project-home" aria-label={`${project.displayName} 项目`} aria-busy={loading || busy}>
      <div className="project-home__scroll">
        <div className="project-home__inner">
          <header className="project-hero">
            <div className="project-hero__icon"><Database size={25} /></div>
            <div className="project-hero__copy">
              <span className="project-hero__eyebrow">数据项目</span>
              <h1>{project.displayName}</h1>
              <button type="button" className="project-path" onClick={onReveal} title={project.rootPath}>
                <FolderOpen size={13} />
                <span>{project.folderName || project.rootPath}</span>
              </button>
            </div>
            <div className="project-hero__actions">
              <button type="button" className="button button--secondary" onClick={onReveal} disabled={busy}>
                <FolderOpen size={14} /> 在 Finder 中显示
              </button>
              <button type="button" className="button button--secondary" onClick={onRescan} disabled={busy || project.scanStatus === "scanning"}>
                <RefreshCw className={cn(project.scanStatus === "scanning" && "is-spinning")} size={14} /> 重新扫描
              </button>
              <button type="button" className="button button--primary" onClick={onNewTask} disabled={busy}>
                <Plus size={14} /> 新建任务
              </button>
            </div>
          </header>

          <div className={cn("project-status-banner", `project-status-banner--${project.scanStatus}`)} role="status">
            <ProjectStatusIcon status={project.scanStatus} />
            <div>
              <strong>{projectStatusLabel(project.scanStatus)}</strong>
              <span>
                {project.scanStatus === "scanning"
                  ? "正在识别 CSV 和 Parquet 文件，完成后即可直接分析。"
                  : project.scanStatus === "stale"
                    ? "文件夹内容发生了变化；当前任务仍使用上一版可查询数据。"
                    : project.lastError || (project.activeRevisionId ? `当前修订 ${project.activeRevisionId}` : "尚未生成可查询的数据修订。")}
              </span>
            </div>
            {project.scanStatus === "missing" && (
              <button type="button" className="button button--secondary" onClick={onRelocate}>重新定位文件夹</button>
            )}
          </div>

          <div className="project-stats" aria-label="项目数据概览">
            <div><Files size={16} /><span><strong>{formatCount(project.fileCount)}</strong><small>支持的文件</small></span></div>
            <div><Table2 size={16} /><span><strong>{formatCount(project.tableCount)}</strong><small>数据表</small></span></div>
            <div><Rows3 size={16} /><span><strong>{formatCount(project.rowCount)}</strong><small>总行数</small></span></div>
            <div><AlertTriangle size={16} /><span><strong>{formatCount(project.warningCount)}</strong><small>警告</small></span></div>
          </div>

          {showBlockingState ? (
            <div className="project-catalog-state">
              <LoaderCircle className="is-spinning" size={24} />
              <strong>正在建立数据目录</strong>
              <span>你可以离开这个页面，扫描会在后台继续。</span>
            </div>
          ) : project.scanStatus === "missing" && !catalog ? (
            <div className="project-catalog-state project-catalog-state--warning">
              <FolderX size={25} />
              <strong>找不到原始文件夹</strong>
              <span>历史任务仍会保留。重新选择移动后的文件夹即可继续更新数据。</span>
              <button type="button" className="button button--primary" onClick={onRelocate}>重新定位文件夹</button>
            </div>
          ) : project.scanStatus === "error" && !catalog ? (
            <div className="project-catalog-state project-catalog-state--warning">
              <FileWarning size={25} />
              <strong>数据目录建立失败</strong>
              <span>{project.lastError || "请检查文件权限或数据格式后重新扫描。"}</span>
              <button type="button" className="button button--primary" onClick={onRescan}>重新扫描</button>
            </div>
          ) : showEmptyState ? (
            <div className="project-catalog-state">
              <FolderSearch size={25} />
              <strong>这个文件夹中还没有可分析的数据表</strong>
              <span>第一版支持 CSV 和 Parquet；放入文件后点击“重新扫描”。</span>
              <button type="button" className="button button--secondary" onClick={onReveal}>打开文件夹</button>
            </div>
          ) : (
            <>
              <section className="project-section" aria-labelledby="project-tables-title">
                <div className="project-section__heading">
                  <div>
                    <span>数据目录</span>
                    <h2 id="project-tables-title">{tables.length} 张表</h2>
                  </div>
                  {catalog?.revision?.completedAt && <small>更新于 {new Date(catalog.revision.completedAt).toLocaleString("zh-CN")}</small>}
                </div>
                <div className="project-table-list">
                  {tables.map((table) => {
                    const open = openTableName === table.name;
                    return (
                      <article className={cn("project-table-card", open && "is-open")} key={table.name}>
                        <button
                          type="button"
                          className="project-table-card__summary"
                          onClick={() => setOpenTableName(open ? null : table.name)}
                          aria-expanded={open}
                        >
                          <span className="project-table-card__icon"><Table2 size={17} /></span>
                          <span className="project-table-card__copy">
                            <strong>{table.name}</strong>
                            <small>{table.sourceFile || table.sourceName || "项目数据"}</small>
                          </span>
                          <span className="project-table-card__metric"><strong>{formatCount(table.rowCount)}</strong><small>行</small></span>
                          <span className="project-table-card__metric"><strong>{formatCount(table.columnCount)}</strong><small>列</small></span>
                          <ChevronDown className="project-table-card__chevron" size={16} />
                        </button>
                        {open && <TableDetail table={table} />}
                      </article>
                    );
                  })}
                </div>
              </section>

              {(catalog?.relationships.length || 0) > 0 && (
                <section className="project-section" aria-labelledby="project-relationships-title">
                  <div className="project-section__heading">
                    <div><span>自动识别</span><h2 id="project-relationships-title">可能的表关系</h2></div>
                    <small>推测关系，分析时仍会验证</small>
                  </div>
                  <div className="project-relationships">
                    {catalog!.relationships.map((relationship, index) => (
                      <div key={`${relationship.leftTable}-${relationship.leftColumn}-${relationship.rightTable}-${relationship.rightColumn}-${index}`}>
                        <Link2 size={14} />
                        <code>{relationship.leftTable}.{relationship.leftColumn}</code>
                        <ArrowRight size={13} />
                        <code>{relationship.rightTable}.{relationship.rightColumn}</code>
                        {relationship.confidence !== undefined && <span>{formatPercent(relationship.confidence)} 置信度</span>}
                      </div>
                    ))}
                  </div>
                </section>
              )}

              {(failedFiles.length > 0 || (catalog?.warnings.length || 0) > 0) && (
                <section className="project-section project-section--warnings" aria-labelledby="project-warnings-title">
                  <div className="project-section__heading">
                    <div><span>需要留意</span><h2 id="project-warnings-title">导入警告</h2></div>
                  </div>
                  <div className="project-warning-list">
                    {failedFiles.map((file) => (
                      <div key={file.relativePath}>
                        <FileWarning size={14} />
                        <span><strong>{file.relativePath}</strong><small>{file.error || `${file.format} 文件未导入`}{file.sizeBytes ? ` · ${formatFileSize(file.sizeBytes)}` : ""}</small></span>
                      </div>
                    ))}
                    {catalog?.warnings.map((warning, index) => (
                      <div key={`${warning.code || "warning"}-${warning.relativePath || index}`}>
                        <AlertTriangle size={14} />
                        <span><strong>{warning.relativePath || warning.code || "扫描警告"}</strong><small>{warning.message}</small></span>
                      </div>
                    ))}
                  </div>
                </section>
              )}
            </>
          )}
        </div>
      </div>
    </section>
  );
}
