export type StageId =
  | "intent_analysis"
  | "context_resolver"
  | "domain_orchestrator"
  | "tool_execution"
  | "validator"
  | "stagnation_check"

export type StageStatus = "pending" | "current" | "completed"

export type MessageRole = "user" | "assistant" | "system"

export interface Message {
  id: string
  role: MessageRole
  content: string
  createdAt: string
  stageId?: StageId
}

export interface TimelineEvent {
  id: string
  stageId?: StageId
  stage: string
  event: string
  timestamp: string
  status?: string
  detail?: Record<string, unknown>
}

export interface DomainOutput {
  id: string
  domain: string
  summary: string
  detail?: string
  tools: string[]
  source: "MCP" | "LLM"
}

export type HistoryStatus = "Success" | "Running" | "Warning"

export interface HistoryItem {
  id: string
  title: string
  status: HistoryStatus
  timestamp: string
  model: string
  domains: string[]
  stageSnapshot: Record<StageId, StageStatus>
  timeline: TimelineEvent[]
  outputs: DomainOutput[]
  messages: Message[]
}

export interface ModelInfo {
  name: string
  display_name: string
  provider: string
  model_id: string
  available: boolean
}

export interface ProgressPayload {
  stage: string
  label: string
  status: string
  summary: string
  detail?: Record<string, unknown>
  timestamp: number
}

export interface StreamPayload {
  type: string
  data: unknown
}

export interface StageDefinition {
  id: StageId
  name: string
  description: string
}
