"use client"

import { StageDefinition, StageId, StageStatus } from "@/lib/types"
import { cn } from "@/lib/utils"

interface StageTimelineProps {
  stages: StageDefinition[]
  snapshot: Record<StageId, StageStatus>
}

export function StageTimeline({ stages, snapshot }: StageTimelineProps) {
  return (
    <div className="space-y-3">
      {stages.map((stage) => {
        const status = snapshot[stage.id] ?? "pending"
        return (
          <div key={stage.id} className="flex items-start gap-3">
            <div className="mt-1">
              {status === "completed" && <div className="w-3 h-3 rounded-full bg-[var(--color-stage-completed)]" />}
              {status === "current" && (
                <div className="w-3 h-3 rounded-full bg-gradient-to-r from-[var(--color-stage-current-from)] to-[var(--color-stage-current-to)] ring-4 ring-[var(--color-stage-current-ring)] animate-pulse" />
              )}
              {status === "pending" && <div className="w-3 h-3 rounded-full border-2 border-[var(--color-stage-pending-border)]" />}
            </div>
            <div className="flex-1">
              <div className="font-medium text-sm text-[var(--color-text-primary)]">{stage.name}</div>
              <div className="text-xs text-[var(--color-text-secondary)] mt-0.5">{stage.description}</div>
            </div>
          </div>
        )
      })}
    </div>
  )
}
