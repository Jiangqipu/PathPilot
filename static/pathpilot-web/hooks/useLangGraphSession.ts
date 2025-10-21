"use client"

import { useCallback, useEffect, useMemo, useRef, useState } from "react"
import {
  DomainOutput,
  HistoryItem,
  HistoryStatus,
  Message,
  ModelInfo,
  ProgressPayload,
  StageId,
  StageStatus,
  StreamPayload,
  TimelineEvent,
} from "@/lib/types"

const stageOrder: StageId[] = [
  "intent_analysis",
  "context_resolver",
  "domain_orchestrator",
  "tool_execution",
  "validator",
  "stagnation_check",
]

const INITIAL_STAGE_STATE: Record<StageId, StageStatus> = stageOrder.reduce((acc, id, index) => {
  acc[id] = index === 0 ? "current" : "pending"
  return acc
}, {} as Record<StageId, StageStatus>)

const progressStageMapping: Record<string, StageId> = {
  query_received: "intent_analysis",
  intent_analysis: "intent_analysis",
  plan_ready: "domain_orchestrator",
  tool_execution: "tool_execution",
  validation: "validator",
  finalizing: "stagnation_check",
  completed: "stagnation_check",
}

const buildStageSnapshot = (activeSnapshot?: Record<StageId, StageStatus>) =>
  stageOrder.reduce((acc, id) => {
    acc[id] = activeSnapshot?.[id] ?? "pending"
    return acc
  }, {} as Record<StageId, StageStatus>)

const formatClock = (iso: string) => new Date(iso).toISOString()

export interface UseLangGraphSessionOptions {
  apiBase?: string
}

export interface UseLangGraphSessionResult {
  history: HistoryItem[]
  liveStageSnapshot: Record<StageId, StageStatus>
  liveTimeline: TimelineEvent[]
  liveOutputs: DomainOutput[]
  liveMessages: Message[]
  currentRunId: string | null
  isStreaming: boolean
  sessionId: string | null
  models: ModelInfo[]
  currentModelName: string
  modelLoading: boolean
  currentDomains: string[]
  ensureSession: () => Promise<string>
  startRun: (query: string, modelLabel: string) => Promise<void>
  handleStreamPayload: (payload: StreamPayload) => void
  resetSession: () => void
  setCurrentModelName: (name: string) => void
  setStreamingFlag: (value: boolean) => void
}

export function useLangGraphSession({ apiBase = "http://127.0.0.1:8090" }: UseLangGraphSessionOptions): UseLangGraphSessionResult {
  const [history, setHistory] = useState<HistoryItem[]>([])
  const [liveStageSnapshot, setLiveStageSnapshot] = useState<Record<StageId, StageStatus>>(INITIAL_STAGE_STATE)
  const [liveTimeline, setLiveTimeline] = useState<TimelineEvent[]>([])
  const [liveOutputs, setLiveOutputs] = useState<DomainOutput[]>([])
  const [liveMessages, setLiveMessages] = useState<Message[]>([])
  const [currentRunId, setCurrentRunId] = useState<string | null>(null)
  const [isStreaming, setStreaming] = useState(false)
  const [sessionId, setSessionId] = useState<string | null>(null)
  const [models, setModels] = useState<ModelInfo[]>([])
  const [currentModelName, setCurrentModelName] = useState("")
  const [modelLoading, setModelLoading] = useState(false)
  const [currentDomains, setCurrentDomains] = useState<string[]>([])

  const stageSnapshotRef = useRef(liveStageSnapshot)
  const timelineRef = useRef(liveTimeline)
  const outputsRef = useRef(liveOutputs)
  const messagesRef = useRef(liveMessages)
  const currentRunIdRef = useRef<string | null>(currentRunId)
  const sessionIdRef = useRef<string | null>(sessionId)

  useEffect(() => {
    stageSnapshotRef.current = liveStageSnapshot
  }, [liveStageSnapshot])
  useEffect(() => {
    timelineRef.current = liveTimeline
  }, [liveTimeline])
  useEffect(() => {
    outputsRef.current = liveOutputs
  }, [liveOutputs])
  useEffect(() => {
    messagesRef.current = liveMessages
  }, [liveMessages])
  useEffect(() => {
    currentRunIdRef.current = currentRunId
  }, [currentRunId])
  useEffect(() => {
    sessionIdRef.current = sessionId
  }, [sessionId])

  useEffect(() => {
    return () => {
      setStreaming(false)
    }
  }, [])

  useEffect(() => {
    const loadModels = async () => {
      setModelLoading(true)
      try {
        const response = await fetch(`${apiBase}/models`, { cache: "no-store" })
        if (!response.ok) throw new Error("Failed to fetch models")
        const payload = (await response.json()) as { models?: ModelInfo[] }
        const list = Array.isArray(payload.models) ? payload.models : []
        const available = list.filter((model) => model.available)
        if (available.length > 0) {
          setModels(available)
          setCurrentModelName(available[0].name)
        } else if (list.length > 0) {
          setModels(list)
          setCurrentModelName(list[0].name)
        }
      } catch (error) {
        console.warn("[LangGraphSession] model fetch error", error)
      } finally {
        setModelLoading(false)
      }
    }
    loadModels().catch(() => setModelLoading(false))
  }, [apiBase])

  const ensureSession = useCallback(async () => {
    if (sessionIdRef.current) return sessionIdRef.current
    const response = await fetch(`${apiBase}/new_session`, {
      method: "POST",
      cache: "no-store",
    })
    if (!response.ok) throw new Error("Failed to create session")
    const payload = (await response.json()) as { session_id: string }
    setSessionId(payload.session_id)
    sessionIdRef.current = payload.session_id
    return payload.session_id
  }, [apiBase])

  const resetSession = useCallback(() => {
    setLiveStageSnapshot(INITIAL_STAGE_STATE)
    setLiveTimeline([])
    setLiveOutputs([])
    setLiveMessages([])
    setCurrentDomains([])
    setCurrentRunId(null)
    stageSnapshotRef.current = INITIAL_STAGE_STATE
    timelineRef.current = []
    outputsRef.current = []
    messagesRef.current = []
    setStreaming(false)
  }, [])

  const updateHistory = useCallback(
    (updater: (current: HistoryItem) => HistoryItem) => {
      const runId = currentRunIdRef.current
      if (!runId) return
      setHistory((prev) =>
        prev.map((item) => {
          if (item.id !== runId) return item
          return updater(item)
        }),
      )
    },
    [],
  )

  const appendTimeline = useCallback(
    (event: TimelineEvent) => {
      setLiveTimeline((prev) => {
        const next = [...prev, event]
        updateHistory((run) => ({ ...run, timeline: next }))
        return next
      })
    },
    [updateHistory],
  )

  const appendMessage = useCallback(
    (message: Message) => {
      setLiveMessages((prev) => {
        const next = [...prev, message]
        updateHistory((run) => ({ ...run, messages: next }))
        return next
      })
    },
    [updateHistory],
  )

  const appendOutputs = useCallback(
    (outputs: DomainOutput[]) => {
      setLiveOutputs(outputs)
      updateHistory((run) => ({ ...run, outputs }))
    },
    [updateHistory],
  )

  const updateStage = useCallback(
    (stageId: StageId, status: StageStatus) => {
      setLiveStageSnapshot((prev) => {
        const next: Record<StageId, StageStatus> = { ...prev }
        const targetIndex = stageOrder.indexOf(stageId)
        if (targetIndex === -1) return prev
        stageOrder.forEach((id, idx) => {
          if (idx < targetIndex) next[id] = "completed"
        })
        next[stageId] = status === "completed" ? "completed" : "current"
        const nextIdx = targetIndex + 1
        stageOrder.forEach((id, idx) => {
          if (idx > targetIndex) next[id] = "pending"
        })
        if (status === "completed" && nextIdx < stageOrder.length) {
          next[stageOrder[nextIdx]] = "current"
        }
        updateHistory((run) => ({ ...run, stageSnapshot: next }))
        return next
      })
    },
    [updateHistory],
  )

  const handleProgressEvent = useCallback(
    (payload: ProgressPayload) => {
      const mappedStage = progressStageMapping[payload.stage]
      if (mappedStage) {
        updateStage(mappedStage, payload.status === "completed" ? "completed" : "current")
      }
      if (payload.stage === "domain_orchestrator" && payload.detail) {
        const detail = payload.detail as Record<string, unknown>
        const domains: string[] = []
        const matches = detail.domains ?? detail.domain_matches
        if (Array.isArray(matches)) {
          matches.forEach((entry) => {
            if (typeof entry === "string") domains.push(entry)
            else if (Array.isArray(entry) && entry.length > 0 && typeof entry[0] === "string") domains.push(entry[0])
            else if (entry && typeof entry === "object" && "name" in entry && typeof entry.name === "string") {
              domains.push(entry.name)
            }
          })
        }
        if (domains.length > 0) {
          setCurrentDomains(domains)
          updateHistory((run) => ({ ...run, domains }))
        }
      }
      appendTimeline({
        id: `${payload.stage}-${payload.timestamp}-${Math.random().toString(16).slice(2)}`,
        stage: payload.label,
        event: payload.summary,
        timestamp: new Date(payload.timestamp * 1000).toISOString(),
      })
    },
    [appendTimeline, updateHistory, updateStage],
  )

  const handleStreamPayload = useCallback(
    (payload: StreamPayload) => {
      if (!payload) return
      switch (payload.type) {
        case "progress_event": {
          const raw = typeof payload.data === "string" ? payload.data : JSON.stringify(payload.data)
          try {
            const parsed = JSON.parse(raw as string) as ProgressPayload
            handleProgressEvent(parsed)
          } catch (error) {
            console.warn("[LangGraphSession] progress parse error", error)
          }
          break
        }
        case "progress": {
          if (typeof payload.data === "string") {
            appendTimeline({
              id: `progress-${Date.now()}`,
              stage: "Progress",
              event: payload.data,
              timestamp: new Date().toISOString(),
            })
          }
          break
        }
        case "log": {
          if (typeof payload.data === "string") {
            appendTimeline({
              id: `log-${Date.now()}`,
              stage: "Log",
              event: payload.data,
              timestamp: new Date().toISOString(),
            })
          }
          break
        }
        case "final_answer": {
          if (typeof payload.data === "string") {
            const stageSnapshot = stageOrder.reduce((acc, id) => {
              acc[id] = "completed"
              return acc
            }, {} as Record<StageId, StageStatus>)
            setLiveStageSnapshot(stageSnapshot)
            stageSnapshotRef.current = stageSnapshot
            const assistantMessage: Message = {
              id: `assistant-${Date.now()}`,
              role: "assistant",
              content: payload.data,
              createdAt: new Date().toISOString(),
              stageId: "tool_execution",
            }
            appendMessage(assistantMessage)
            const outputs = [
              {
                id: `output-${Date.now()}`,
                domain: "Aggregated Insight",
                summary: payload.data.slice(0, 200),
                detail: payload.data,
                tools: currentDomains,
                source: "LLM" as const,
              },
            ]
            appendOutputs(outputs)
            updateHistory((run) => ({
              ...run,
              status: "Success",
              timestamp: new Date().toISOString(),
              stageSnapshot,
              timeline: timelineRef.current,
              outputs,
              messages: messagesRef.current,
            }))
            setStreaming(false)
          }
          break
        }
        case "error": {
          if (typeof payload.data === "string") {
            appendTimeline({
              id: `error-${Date.now()}`,
              stage: "Error",
              event: payload.data,
              timestamp: new Date().toISOString(),
            })
          }
          setStreaming(false)
          updateHistory((run) => ({ ...run, status: "Warning" }))
          break
        }
        case "end_of_stream": {
          setStreaming(false)
          break
        }
        default:
          break
      }
    },
    [appendMessage, appendOutputs, appendTimeline, currentDomains, handleProgressEvent, updateHistory],
  )

  const startRun = useCallback(
    async (query: string, modelLabel: string) => {
      await ensureSession()
      const runId = `run-${Date.now()}`
      const timestamp = new Date().toISOString()
      const userMessage: Message = {
        id: `user-${Date.now()}`,
        role: "user",
        content: query,
        createdAt: timestamp,
      }
      setStreaming(true)
      setLiveStageSnapshot(INITIAL_STAGE_STATE)
      setLiveOutputs([])
      setLiveMessages([userMessage])
      setLiveTimeline([
        {
          id: `user-${runId}`,
          stage: "User",
          event: query,
          timestamp,
        },
      ])
      setCurrentDomains([])
      stageSnapshotRef.current = INITIAL_STAGE_STATE
      timelineRef.current = [
        {
          id: `user-${runId}`,
          stage: "User",
          event: query,
          timestamp,
        },
      ]
      outputsRef.current = []
      messagesRef.current = [userMessage]
      const newRun: HistoryItem = {
        id: runId,
        title: query,
        status: "Running",
        timestamp,
        model: modelLabel,
        domains: [],
        stageSnapshot: { ...INITIAL_STAGE_STATE },
        timeline: timelineRef.current,
        outputs: [],
        messages: [userMessage],
      }
      setHistory((prev) => [newRun, ...prev])
      setCurrentRunId(runId)
      currentRunIdRef.current = runId
    },
    [ensureSession],
  )

  return {
    history,
    liveStageSnapshot,
    liveTimeline,
    liveOutputs,
    liveMessages,
    currentRunId,
    isStreaming,
    sessionId,
    models,
    currentModelName,
    modelLoading,
    currentDomains,
    ensureSession,
    startRun,
    handleStreamPayload,
    resetSession,
    setCurrentModelName,
    setStreamingFlag: setStreaming,
  }
}
