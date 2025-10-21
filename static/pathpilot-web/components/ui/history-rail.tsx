"use client"

import { HistoryItem, HistoryStatus } from "@/lib/types"
import { cn } from "@/lib/utils"
import { ChevronLeft, ChevronRight } from "lucide-react"

interface HistoryRailProps {
  collapsed: boolean
  onToggle: () => void
  history: HistoryItem[]
  selectedId: string | null
  onSelect: (run: HistoryItem) => void
}

const STATUS_BADGE_STYLES: Record<HistoryStatus, string> = {
  Success: "bg-[var(--color-status-success-bg)] text-[var(--color-status-success-text)]",
  Running: "bg-[var(--color-status-running-bg)] text-[var(--color-status-running-text)]",
  Warning: "bg-[var(--color-status-warning-bg)] text-[var(--color-status-warning-text)]",
}

const STATUS_BADGE_LABELS: Record<HistoryStatus, string> = {
  Success: "Success",
  Running: "Running",
  Warning: "Needs Attention",
}

const formatRelative = (iso: string) => {
  try {
    const diff = Date.now() - new Date(iso).getTime()
    const minutes = Math.round(diff / 60000)
    if (minutes < 1) return "Just now"
    if (minutes < 60) return `${minutes} min ago`
    const hours = Math.round(minutes / 60)
    if (hours < 24) return `${hours} hours ago`
    const days = Math.round(hours / 24)
    return `${days} days ago`
  } catch {
    return iso
  }
}

export function HistoryRail({ collapsed, onToggle, history, selectedId, onSelect }: HistoryRailProps) {
  return (
    <div className={cn("transition-all duration-300 flex-shrink-0", collapsed ? "w-[60px]" : "w-[280px]")}
    >
      <div className="bg-[var(--color-surface-card)] rounded-3xl shadow-[0_24px_60px_-32px_rgba(15,23,42,0.22)] p-4 h-[calc(100vh-4rem)] flex flex-col">
        <div className="flex items-center justify-between mb-4">
          {!collapsed && <h3 className="font-semibold text-[var(--color-text-primary)] text-sm">History</h3>}
          <button
            onClick={onToggle}
            className="p-1.5 hover:bg-[var(--color-surface-hover)] rounded-lg transition-colors"
            type="button"
          >
            {collapsed ? <ChevronRight className="w-4 h-4" /> : <ChevronLeft className="w-4 h-4" />}
          </button>
        </div>

        <div className="flex-1 overflow-y-auto space-y-2">
          {history.map((run) => (
            <button
              key={run.id}
              onClick={() => onSelect(run)}
              className={cn(
                "w-full text-left p-3 rounded-xl transition-all hover:bg-[var(--color-surface-hover)]",
                selectedId === run.id
                  ? "bg-[var(--color-surface-selected)] border border-[var(--color-surface-selected-border)]"
                  : "border border-transparent",
              )}
              title={collapsed ? run.title : undefined}
              type="button"
            >
              {collapsed ? (
                <div className="flex justify-center">
                  <div
                    className={cn(
                      "w-2 h-2 rounded-full",
                      run.status === "Success"
                        ? "bg-[var(--color-status-success)]"
                        : run.status === "Running"
                          ? "bg-[var(--color-status-running)]"
                          : "bg-[var(--color-status-warning)]",
                    )}
                  />
                </div>
              ) : (
                <>
                  <div className="font-medium text-sm text-[var(--color-text-primary)] mb-1 line-clamp-1">
                    {run.title}
                  </div>
                  <div className="flex flex-wrap gap-1 mb-2">
                    {run.domains.map((domain) => (
                      <span
                        key={domain}
                        className="text-xs px-2 py-0.5 bg-[var(--color-tag-neutral-bg)] text-[var(--color-tag-neutral-text)] rounded-full"
                      >
                        {domain}
                      </span>
                    ))}
                  </div>
                  <div className="flex items-center justify-between text-xs">
                    <span className={cn("px-2 py-0.5 rounded-full", STATUS_BADGE_STYLES[run.status])}>
                      {STATUS_BADGE_LABELS[run.status]}
                    </span>
                    <span className="text-[var(--color-text-tertiary)]">{formatRelative(run.timestamp)}</span>
                  </div>
                  <div className="text-xs text-[var(--color-text-tertiary)] mt-1">{run.model}</div>
                </>
              )}
            </button>
          ))}
        </div>
      </div>
    </div>
  )
}
