import { clsx, type ClassValue } from "clsx"
import { twMerge } from "tailwind-merge"
import { StageId, StageStatus } from "@/lib/types"

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs))
}

export const buildStageSnapshot = (activeSnapshot?: Record<StageId, StageStatus>) =>
  (activeSnapshot ? activeSnapshot : {}) as Record<StageId, StageStatus>

