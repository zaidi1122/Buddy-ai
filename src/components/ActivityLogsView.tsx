import { useMemo, useState } from 'react';
import {
  Search,
  Trash2,
  CheckCircle2,
  AlertTriangle,
  XCircle,
  Info,
  ArrowLeft,
  ScrollText,
  FilterX,
} from 'lucide-react';
import { ActivityLogEntry, LogCategory, LogStatus } from '../types/buddy';
import { ConfirmDialog } from './ConfirmDialog';

interface ActivityLogsViewProps {
  logs: ActivityLogEntry[];
  backendConnected?: boolean;
  compactDensity: boolean;
  confirmBeforeClear: boolean;
  onClearLogs: () => void;
  onBackToDashboard: () => void;
}

export function ActivityLogsView({
  logs,
  backendConnected = true,
  compactDensity,
  confirmBeforeClear,
  onClearLogs,
  onBackToDashboard,
}: ActivityLogsViewProps) {
  const [searchQuery, setSearchQuery] = useState('');
  const [selectedCategory, setSelectedCategory] = useState<'all' | LogCategory>('all');
  const [selectedStatus, setSelectedStatus] = useState<'all' | LogStatus>('all');
  const [confirmOpen, setConfirmOpen] = useState(false);

  const filteredLogs = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    return logs.filter((entry) => {
      if (selectedCategory !== 'all' && entry.category !== selectedCategory) return false;
      if (selectedStatus !== 'all' && entry.status !== selectedStatus) return false;
      if (
        q &&
        !entry.message.toLowerCase().includes(q) &&
        !entry.category.toLowerCase().includes(q) &&
        !entry.timestamp.toLowerCase().includes(q) &&
        !(entry.error_detail || '').toLowerCase().includes(q)
      ) {
        return false;
      }
      return true;
    });
  }, [logs, searchQuery, selectedCategory, selectedStatus]);

  const hasActiveFilters =
    searchQuery.trim() !== '' || selectedCategory !== 'all' || selectedStatus !== 'all';

  const resetFilters = () => {
    setSearchQuery('');
    setSelectedCategory('all');
    setSelectedStatus('all');
  };

  const handleClearClick = () => {
    if (logs.length === 0) return;
    if (confirmBeforeClear) {
      setConfirmOpen(true);
    } else {
      onClearLogs();
    }
  };

  const renderStatusBadge = (status: LogStatus) => {
    switch (status) {
      case LogStatus.SUCCESS:
        return (
          <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-emerald-700 dark:text-emerald-400 whitespace-nowrap">
            <CheckCircle2 className="h-3.5 w-3.5 shrink-0" />
            Success
          </span>
        );
      case LogStatus.WARNING:
        return (
          <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-amber-700 dark:text-amber-400 whitespace-nowrap">
            <AlertTriangle className="h-3.5 w-3.5 shrink-0" />
            Warning
          </span>
        );
      case LogStatus.ERROR:
        return (
          <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-rose-700 dark:text-rose-400 whitespace-nowrap">
            <XCircle className="h-3.5 w-3.5 shrink-0" />
            Error
          </span>
        );
      case LogStatus.INFO:
        return (
          <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-zinc-600 dark:text-zinc-400 whitespace-nowrap">
            <Info className="h-3.5 w-3.5 shrink-0" />
            Info
          </span>
        );
    }
  };

  return (
    <div className="mx-auto w-full max-w-[1100px] px-4 py-6 sm:px-6 lg:py-8 animate-panel-enter">
      <div className="rounded-[24px] border border-zinc-200 dark:border-[#34303f] bg-white dark:bg-[#111115] p-6 sm:p-8">
        {/* Header */}
        <div className="flex flex-col gap-4 border-b border-zinc-200/80 dark:border-[#2a2832] pb-6 sm:flex-row sm:items-start sm:justify-between">
          <div>
            <h1 className="text-2xl font-semibold tracking-tight text-zinc-900 dark:text-zinc-50">
              Activity / Logs
            </h1>
            <p className="mt-1.5 text-sm text-zinc-600 dark:text-zinc-400">
              Persistent SQLite activity log capturing backend startup/shutdown, state transitions,
              Emergency Stop events, settings, credentials, and error diagnostics.
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2.5 shrink-0">
            <button
              type="button"
              onClick={handleClearClick}
              disabled={!backendConnected || logs.length === 0}
              className={`inline-flex items-center gap-1.5 rounded-xl border px-3.5 py-2 text-xs font-semibold transition-colors whitespace-nowrap shrink-0 ${
                !backendConnected || logs.length === 0
                  ? 'cursor-not-allowed border-zinc-200 dark:border-zinc-800 text-zinc-400 dark:text-zinc-600'
                  : 'cursor-pointer border-rose-500/40 bg-rose-500/10 text-rose-700 dark:text-rose-300 hover:bg-rose-500/20'
              }`}
            >
              <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
              Clear Logs
            </button>

            <button
              type="button"
              onClick={onBackToDashboard}
              className="inline-flex items-center gap-1.5 rounded-xl border border-zinc-200 dark:border-zinc-800 px-3.5 py-2 text-xs font-medium text-zinc-700 dark:text-zinc-300 hover:bg-zinc-100 dark:hover:bg-zinc-800 transition-colors whitespace-nowrap shrink-0 cursor-pointer"
            >
              <ArrowLeft className="h-3.5 w-3.5" />
              Back to Dashboard
            </button>
          </div>
        </div>

        {!backendConnected && (
          <div
            role="alert"
            className="mt-5 flex items-center gap-2 rounded-xl border border-rose-500/40 bg-rose-500/10 px-4 py-2.5 text-xs text-rose-700 dark:text-rose-300"
          >
            <AlertTriangle className="h-4 w-4 shrink-0" aria-hidden="true" />
            <span>
              Backend is currently offline. Showing last synced records; log clearing is disabled until reconnected.
            </span>
          </div>
        )}

        {/* Search & Filters */}
        <div className="mt-6 flex flex-col gap-3 lg:flex-row lg:items-center lg:justify-between">
          <div className="relative flex-1 max-w-md">
            <Search className="pointer-events-none absolute left-3.5 top-1/2 h-4 w-4 -translate-y-1/2 text-zinc-400" />
            <input
              type="search"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              placeholder="Search activity messages, errors, or timestamps..."
              aria-label="Search activity logs"
              className="w-full rounded-xl border border-zinc-200 dark:border-zinc-800 bg-zinc-50 dark:bg-[#0d0d11] py-2.5 pl-10 pr-4 text-sm text-zinc-900 dark:text-zinc-100 placeholder:text-zinc-400 focus:border-[#c6f432] focus:outline-none"
            />
          </div>

          <div className="flex flex-wrap items-center gap-2.5">
            <select
              aria-label="Filter by category"
              value={selectedCategory}
              onChange={(e) => setSelectedCategory(e.target.value as 'all' | LogCategory)}
              className="rounded-xl border border-zinc-200 dark:border-zinc-800 bg-zinc-50 dark:bg-[#0d0d11] px-3 py-2 text-xs font-medium text-zinc-800 dark:text-zinc-200 focus:border-[#c6f432] focus:outline-none cursor-pointer"
            >
              <option value="all">All Categories</option>
              {Object.values(LogCategory).map((cat) => (
                <option key={cat} value={cat}>
                  {cat}
                </option>
              ))}
            </select>

            <div className="flex items-center gap-1 rounded-xl bg-zinc-100 dark:bg-zinc-900 p-1">
              {(['all', LogStatus.SUCCESS, LogStatus.WARNING, LogStatus.ERROR, LogStatus.INFO] as const).map(
                (st) => (
                  <button
                    key={st}
                    type="button"
                    onClick={() => setSelectedStatus(st)}
                    className={`rounded-lg px-2.5 py-1.5 text-xs font-medium capitalize transition-colors whitespace-nowrap cursor-pointer ${
                      selectedStatus === st
                        ? 'bg-white dark:bg-[#22222a] text-zinc-950 dark:text-[#c6f432] shadow-xs'
                        : 'text-zinc-600 dark:text-zinc-400 hover:text-zinc-900 dark:hover:text-zinc-200'
                    }`}
                  >
                    {st}
                  </button>
                )
              )}
            </div>
          </div>
        </div>

        {/* Log Table or Empty State */}
        <div className="mt-6 overflow-hidden rounded-xl border border-zinc-200 dark:border-zinc-800">
          {filteredLogs.length === 0 ? (
            <div className="flex min-h-[260px] flex-col items-center justify-center bg-zinc-50/40 dark:bg-[#0d0d11] px-6 py-12 text-center">
              <div className="flex h-12 w-12 items-center justify-center rounded-2xl border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-[#16161c] text-zinc-400">
                <ScrollText className="h-6 w-6" />
              </div>
              <h2 className="mt-4 text-base font-semibold text-zinc-900 dark:text-zinc-100">
                {logs.length === 0 ? 'No activity records yet' : 'No matching activity records'}
              </h2>
              <p className="mt-1.5 max-w-md text-sm text-zinc-600 dark:text-zinc-400">
                {logs.length === 0
                  ? 'Activity logs are empty. Backend lifecycle, state changes, and user operations will appear here.'
                  : 'Try adjusting your search query, category filter, or status filter.'}
              </p>
              {hasActiveFilters && (
                <button
                  type="button"
                  onClick={resetFilters}
                  className="mt-4 inline-flex items-center gap-1.5 rounded-xl border border-zinc-300 dark:border-zinc-700 bg-white dark:bg-[#16161c] px-4 py-2 text-xs font-semibold text-zinc-800 dark:text-zinc-200 hover:bg-zinc-100 dark:hover:bg-zinc-800 transition-colors cursor-pointer"
                >
                  <FilterX className="h-3.5 w-3.5" />
                  Reset Filters
                </button>
              )}
            </div>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full border-collapse text-left">
                <thead>
                  <tr className="border-b border-zinc-200 dark:border-zinc-800 bg-zinc-50 dark:bg-[#16161b] text-xs font-semibold text-zinc-600 dark:text-zinc-400">
                    <th scope="col" className="px-4 py-3 whitespace-nowrap">Timestamp</th>
                    <th scope="col" className="px-4 py-3 whitespace-nowrap">Category</th>
                    <th scope="col" className="px-4 py-3">Activity</th>
                    <th scope="col" className="px-4 py-3 text-right whitespace-nowrap">Status</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-zinc-200/80 dark:divide-zinc-800/80 text-sm">
                  {filteredLogs.map((entry) => (
                    <tr
                      key={entry.id}
                      className="hover:bg-zinc-50 dark:hover:bg-[#16161c] transition-colors"
                    >
                      <td
                        className={`px-4 font-mono-tabular text-xs text-zinc-500 dark:text-zinc-400 whitespace-nowrap align-top ${
                          compactDensity ? 'py-2' : 'py-3'
                        }`}
                      >
                        {entry.timestamp}
                      </td>
                      <td
                        className={`px-4 text-xs font-medium text-zinc-700 dark:text-zinc-300 whitespace-nowrap align-top ${
                          compactDensity ? 'py-2' : 'py-3'
                        }`}
                      >
                        {entry.category}
                      </td>
                      <td
                        className={`px-4 text-zinc-800 dark:text-zinc-200 align-top ${
                          compactDensity ? 'py-2' : 'py-3'
                        }`}
                      >
                        <div>{entry.message}</div>
                        {entry.error_detail && (
                          <div className="mt-1 font-mono-tabular text-xs text-rose-600 dark:text-rose-400">
                            Detail: {entry.error_detail}
                          </div>
                        )}
                      </td>
                      <td
                        className={`px-4 text-right align-top ${compactDensity ? 'py-2' : 'py-3'}`}
                      >
                        <div className="inline-flex justify-end">{renderStatusBadge(entry.status)}</div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>

        <div className="mt-3 flex items-center justify-between text-xs text-zinc-500 dark:text-zinc-400 tabular-nums">
          <span>
            Showing {filteredLogs.length} of {logs.length} persistent records
          </span>
          <span>SQLite Activity Log · Phase 3 Backend</span>
        </div>
      </div>

      <ConfirmDialog
        open={confirmOpen}
        title="Clear Activity Logs?"
        description="This permanently deletes all recorded activity log entries from the local SQLite database. This action cannot be undone."
        confirmLabel="Clear All Logs"
        variant="danger"
        onConfirm={() => {
          setConfirmOpen(false);
          onClearLogs();
        }}
        onCancel={() => setConfirmOpen(false)}
      />
    </div>
  );
}
