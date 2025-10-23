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
  Success: "bg-[#e7f5ee] text-[#1c7a4f]",
  Running: "bg-[#e8f0ff] text-[#4254d0]",
  Warning: "bg-[#fff4e5] text-[#c27803]",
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
    if (hours < 24) return `${hours} h ago`
    const days = Math.round(hours / 24)
    return `${days} d ago`
  } catch {
    return iso
  }
}

export function HistoryRail({ collapsed, onToggle, history, selectedId, onSelect }: HistoryRailProps) {
  return (
    <aside className={cn("flex-shrink-0 transition-all duration-300", collapsed ? "w-[68px]" : "w-[260px]")}>
      <div className="relative h-[calc(100vh-6rem)] rounded-3xl border border-[#e2e4ec] bg-[#f7f8fc] shadow-[0_32px_60px_-45px_rgba(46,62,102,0.55)]">
        <button
          type="button"
          onClick={onToggle}
          className="absolute right-3 top-3 rounded-full bg-white p-1.5 text-neutral-500 shadow-sm hover:bg-neutral-50"
        >
          {collapsed ? <ChevronRight className="h-4 w-4" /> : <ChevronLeft className="h-4 w-4" />}
        </button>

        {collapsed ? (
          <div className="flex h-full items-center justify-center px-2">
            <span
              className="text-[11px] font-semibold tracking-[0.35em] text-neutral-500"
              style={{ writingMode: "vertical-rl", transform: "rotate(180deg)" }}
            >
              History
            </span>
          </div>
        ) : (
          <div className="flex h-full flex-col overflow-hidden">
            <header className="px-6 pb-5 pt-8">
              <p className="text-[11px] uppercase tracking-[0.3em] text-neutral-400">History</p>
              <h3 className="mt-2 text-sm font-semibold text-neutral-800">PathPilot Runs</h3>
            </header>
            <div className="flex-1 space-y-3 overflow-y-auto px-4 pb-6">
              {history.length === 0 ? (
                <div className="rounded-2xl border border-white/70 bg-white/80 px-4 py-5 text-center text-xs text-neutral-500 backdrop-blur">
                  No runs yet. Try sending a new query.
                </div>
              ) : (
                history.map((run) => (
                  <button
                    key={run.id}
                    type="button"
                    onClick={() => onSelect(run)}
                    className={cn(
                      "w-full rounded-2xl border px-4 py-3 text-left transition backdrop-blur-sm",
                      selectedId === run.id
                        ? "border-[#c7d2fe] bg-white shadow-[0_18px_36px_-28px_rgba(79,70,229,0.35)]"
                        : "border-transparent bg-white/80 hover:border-[#d0d4e8] hover:bg-white",
                    )}
                  >
                    <div className="flex items-start justify-between">
                      <p className="line-clamp-1 text-sm font-medium text-neutral-800">{run.title}</p>
                      <span
                        className={cn(
                          "ml-2 rounded-full px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wide",
                          STATUS_BADGE_STYLES[run.status],
                        )}
                      >
                        {STATUS_BADGE_LABELS[run.status]}
                      </span>
                    </div>
                    {run.domains.length > 0 && (
                      <div className="mt-2 flex flex-wrap gap-1">
                        {run.domains.map((domain) => (
                          <span
                            key={domain}
                            className="rounded-full bg-[#eef1ff] px-2 py-0.5 text-[11px] text-[#4f5b8c]"
                          >
                            {domain}
                          </span>
                        ))}
                      </div>
                    )}
                    <div className="mt-3 flex items-center justify-between text-[11px] text-neutral-500">
                      <span>{run.model}</span>
                      <span>{formatRelative(run.timestamp)}</span>
                    </div>
                  </button>
                ))
              )}
            </div>
          </div>
        )}
      </div>
    </aside>
  )
}
