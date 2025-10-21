"use client"

import { useCallback, useEffect, useMemo, useRef, useState } from "react"
import { Plus, FileText, Send, Paperclip } from "lucide-react"

import { HistoryRail } from "@/components/ui/history-rail"
import { StageTimeline } from "@/components/ui/stage-timeline"
import { useLangGraphSession } from "@/hooks/useLangGraphSession"
import { STAGES } from "@/lib/constants"
import { cn } from "@/lib/utils"
import { DomainOutput, HistoryItem, TimelineEvent } from "@/lib/types"

const API_BASE = process.env.NEXT_PUBLIC_API_BASE ?? "http://127.0.0.1:8090"

const formatClock = (iso: string) => new Date(iso).toLocaleTimeString()

export default function PathPilotConsole() {
  const [isHistoryCollapsed, setHistoryCollapsed] = useState(false)
  const [activeTab, setActiveTab] = useState<"timeline" | "output">("timeline")
  const [viewRunId, setViewRunId] = useState<string | null>(null)
  const [inputValue, setInputValue] = useState("")

  const eventSourceRef = useRef<EventSource | null>(null)

  const {
    history,
    liveStageSnapshot,
    liveTimeline,
    liveOutputs,
    liveMessages,
    currentRunId,
    isStreaming,
    models,
    currentModelName,
    modelLoading,
    currentDomains,
    ensureSession,
    startRun,
    handleStreamPayload,
    resetSession,
    setCurrentModelName,
    setStreamingFlag,
  } = useLangGraphSession({
    apiBase: API_BASE,
    stages: STAGES,
    resolveModelLabel: (name) => models.find((m) => m.name === name)?.display_name ?? "Back-end default",
  })

  const resolveModelLabel = useCallback(
    (name: string) => models.find((m) => m.name === name)?.display_name ?? "Back-end default",
    [models],
  )

  useEffect(() => {
    return () => {
      eventSourceRef.current?.close()
      eventSourceRef.current = null
    }
  }, [])

  const viewedRun: HistoryItem | null = useMemo(() => {
    if (viewRunId) {
      return history.find((run) => run.id === viewRunId) ?? null
    }
    if (currentRunId) {
      return history.find((run) => run.id === currentRunId) ?? null
    }
    return null
  }, [history, viewRunId, currentRunId])

  const displayStageSnapshot = viewedRun ? viewedRun.stageSnapshot : liveStageSnapshot
  const displayTimeline: TimelineEvent[] = viewedRun ? viewedRun.timeline : liveTimeline
  const displayOutputs: DomainOutput[] = viewedRun ? viewedRun.outputs : liveOutputs
  const displayMessages = viewedRun ? viewedRun.messages : liveMessages
  const displayDomains = viewedRun ? viewedRun.domains : currentDomains
  const displayModel = viewedRun ? viewedRun.model : resolveModelLabel(currentModelName)
  const displayTitle = viewedRun ? viewedRun.title : inputValue
  const displayStatus = viewedRun ? viewedRun.status : isStreaming ? "Running" : "Success"

  const successCount = useMemo(
    () => history.filter((run) => run.status === "Success").length,
    [history],
  )
  const avgConcurrency = useMemo(() => {
    if (history.length === 0) return null
    const total = history.reduce((sum, run) => sum + Math.max(run.domains.length, 1), 0)
    return total / history.length
  }, [history])
  const successRate = useMemo(() => {
    if (history.length === 0) return null
    return (successCount / history.length) * 100
  }, [history, successCount])

  const connectStream = useCallback(
    async (query: string) => {
      const sessionId = await ensureSession()
      eventSourceRef.current?.close()
      const url = new URL(`${API_BASE}/stream/${sessionId}`)
      url.searchParams.set("query", query)
      url.searchParams.set("model", currentModelName || "auto")
      const source = new EventSource(url.toString())
      source.onmessage = (event) => {
        try {
          const payload = JSON.parse(event.data)
          if (payload?.type === "end_of_stream") {
            setStreamingFlag(false)
            source.close()
            if (eventSourceRef.current === source) {
              eventSourceRef.current = null
            }
            return
          }
          handleStreamPayload(payload)
        } catch (error) {
          console.warn("[PathPilot] stream parse error", error, event.data)
        }
      }
      source.onerror = (event) => {
        console.error("[PathPilot] stream error", event)
        setStreamingFlag(false)
        source.close()
        eventSourceRef.current = null
      }
      eventSourceRef.current = source
    },
    [ensureSession, currentModelName, handleStreamPayload, setStreamingFlag],
  )

  const handleSend = useCallback(async () => {
    const trimmed = inputValue.trim()
    if (!trimmed || isStreaming) return
    setInputValue("")
    const modelLabel = resolveModelLabel(currentModelName)
    await startRun(trimmed, modelLabel)
    setViewRunId(null)
    await connectStream(trimmed)
  }, [connectStream, currentModelName, inputValue, isStreaming, resolveModelLabel, setStreamingFlag, startRun])

  const handleSelectRun = useCallback((run: HistoryItem) => {
    setViewRunId(run.id)
    eventSourceRef.current?.close()
    eventSourceRef.current = null
  }, [])

  const handleNewConversation = useCallback(async () => {
    eventSourceRef.current?.close()
    eventSourceRef.current = null
    setViewRunId(null)
    setInputValue("")
    resetSession()
    await ensureSession().catch((error) => console.error("[PathPilot] ensure session", error))
  }, [ensureSession, resetSession])

  return (
    <div className="min-h-screen bg-[var(--color-page-background)] relative overflow-hidden">
      <div className="absolute top-0 left-0 w-96 h-96 bg-gradient-to-br from-slate-100/30 to-transparent rounded-full blur-3xl" />
      <div className="absolute bottom-0 right-0 w-96 h-96 bg-gradient-to-tl from-blue-50/30 to-transparent rounded-full blur-3xl" />

  …
      <div className="relative flex max-w-[1400px] mx-auto gap-6 p-8">
        <HistoryRail
          collapsed={isHistoryCollapsed}
          onToggle={() => setHistoryCollapsed((prev) => !prev)}
          history={history}
          selectedId={viewRunId ?? currentRunId}
          onSelect={handleSelectRun}
        />

        <div className="flex-1 min-w-0">
          <div className="bg-[var(--color-surface-card)] rounded-[28px] shadow-[0_24px_60px_-32px_rgba(15,23,42,0.22)] h-[calc(100vh-4rem)] flex flex-col">
            <div className="px-10 pt-12 pb-6 border-b border-[var(--color-border-light)]">
              <div className="flex items-start justify-between mb-2">
                <div>
                  <h1 className="text-[32px] font-semibold text-[var(--color-text-primary)] mb-2">
                    PathPilot Retrieval Console
                  </h1>
                  <p className="text-[18px] text-[var(--color-text-secondary)]">
                    Graph-native retrieval powered by LangGraph + LLM orchestration
                  </p>
                </div>
                <div className="flex gap-2">
                  <button
                    onClick={handleNewConversation}
                    className="flex items-center gap-2 px-4 py-2 bg-gradient-to-r from-[var(--color-brand-primary)] to-[var(--color-brand-primary-light)] text-white rounded-full hover:opacity-90 transition-opacity font-medium text-sm"
                    type="button"
                  >
                    <Plus className="w-4 h-4" />
                    New Conversation
                  </button>
                  <a
                    href="https://github.com/yn/pathpilot/blob/main/pp-cdx/AGENTS.md"
                    target="_blank"
                    rel="noreferrer"
                    className="px-4 py-2 border border-[var(--color-border-accent)] text-[var(--color-text-secondary)] rounded-full hover:bg-[var(--color-surface-hover)] transition-colors font-medium text-sm flex items-center gap-2"
                  >
                    <FileText className="w-4 h-4" /> Docs
                  </a>
                </div>
              </div>
            </div>

            <div className="px-10 py-6 border-b border-[var(--color-border-light)]">
              <div className="mb-4 flex flex-wrap items-center gap-4 text-sm text-[var(--color-text-secondary)]">
                <span className="font-medium">
                  Model: {modelLoading ? "Loading…" : displayModel}
                </span>
                <span>Domains: {displayDomains.length > 0 ? displayDomains.join(", ") : "—"}</span>
                <span>Parallel fan-out: {displayDomains.length || 0}</span>
                <span>Status: {displayStatus}</span>
                <div className="flex items-center gap-2 text-xs text-[var(--color-text-tertiary)]">
                  <span>Current model:</span>
                  {models.length > 0 ? (
                    <select
                      value={currentModelName}
                      onChange={(event) => setCurrentModelName(event.target.value)}
                      className="rounded-full border border-[var(--color-border-medium)] bg-white px-3 py-1 text-xs text-[var(--color-text-primary)] outline-none transition hover:border-[var(--color-border-accent)] focus:border-[var(--color-brand-accent)]"
                    >
                      {models.map((model) => (
                        <option key={model.name} value={model.name}>
                          {model.display_name}
                        </option>
                      ))}
                      <option value="auto">Auto</option>
                    </select>
                  ) : (
                    <span>No models detected (using backend default)</span>
                  )}
                </div>
              </div>

              {displayTitle && (
                <p className="mb-3 text-xs text-[var(--color-text-tertiary)]">Current query: {displayTitle}</p>
              )}

              <StageTimeline stages={STAGES} snapshot={displayStageSnapshot} />
            </div>

            <div className="flex-1 overflow-hidden flex flex-col">
              <div className="px-10 pt-4 flex gap-4 border-b border-[var(--color-border-light)]">
                <button
                  onClick={() => setActiveTab("timeline")}
                  className={cn(
                    "pb-3 px-1 text-sm font-medium transition-colors border-b-2",
                    activeTab === "timeline"
                      ? "border-[var(--color-brand-accent)] text-[var(--color-brand-accent)]"
                      : "border-transparent text-[var(--color-text-secondary)] hover:text-[var(--color-text-primary)]",
                  )}
                  type="button"
                >
                  Run Timeline
                </button>
                <button
                  onClick={() => setActiveTab("output")}
                  className={cn(
                    "pb-3 px-1 text-sm font-medium transition-colors border-b-2",
                    activeTab === "output"
                      ? "border-[var(--color-brand-accent)] text-[var(--color-brand-accent)]"
                      : "border-transparent text-[var(--color-text-secondary)] hover:text-[var(--color-text-primary)]",
                  )}
                  type="button"
                >
                  Aggregated Output
                </button>
              </div>

              <div className="flex-1 overflow-y-auto px-10 py-6">
                {activeTab === "timeline" ? (
                  displayTimeline.length === 0 ? (
                    <p className="text-sm text-[var(--color-text-tertiary)]">Stage activity will appear here once a run starts.</p>
                  ) : (
                    <div className="space-y-3">
                      {displayTimeline.map((event) => (
                        <div key={event.id} className="flex gap-3 p-3 bg-[var(--color-surface-subtle)] rounded-xl">
                          <div className="text-xs text-[var(--color-text-tertiary)] font-mono">{formatClock(event.timestamp)}</div>
                          <div className="flex-1">
                            <div className="text-xs font-medium text-[var(--color-brand-accent)] mb-1">{event.stage}</div>
                            <div className="text-sm text-[var(--color-text-primary)] whitespace-pre-wrap">{event.event}</div>
                          </div>
                        </div>
                      ))}
                    </div>
                  )
                ) : displayOutputs.length === 0 ? (
                  <p className="text-sm text-[var(--color-text-tertiary)]">Outputs will appear once validation finishes.</p>
                ) : (
                  <div className="space-y-4">
                    {displayOutputs.map((output) => (
                      <div key={output.id} className="p-4 border border-[var(--color-border-medium)] rounded-xl">
                        <div className="flex items-center justify-between mb-3">
                          <h4 className="font-semibold text-[var(--color-text-primary)]">{output.domain}</h4>
                          <span
                            className={cn(
                              "text-xs px-2 py-1 rounded-full",
                              output.source === "MCP"
                                ? "bg-[var(--color-tag-mcp-bg)] text-[var(--color-tag-mcp-text)]"
                                : "bg-[var(--color-tag-llm-bg)] text-[var(--color-tag-llm-text)]",
                            )}
                          >
                            {output.source}
                          </span>
                        </div>
                        <div className="flex flex-wrap gap-2 mb-3">
                          {output.tools.map((tool) => (
                            <span
                              key={tool}
                              className="text-xs px-2 py-1 bg-[var(--color-tag-tool-bg)] text-[var(--color-tag-tool-text)] rounded-full font-mono"
                            >
                              {tool}
                            </span>
                          ))}
                        </div>
                        <p className="text-sm text-[var(--color-text-secondary)] whitespace-pre-wrap">{output.summary}</p>
                        {output.detail && (
                          <p className="mt-2 text-xs text-[var(--color-text-tertiary)] whitespace-pre-wrap">{output.detail}</p>
                        )}
                      </div>
                    ))}
                  </div>
                )}
              </div>

              <div className="px-10 py-4 border-t border-[var(--color-border-light)] max-h-[220px] overflow-y-auto">
                <div className="space-y-3">
                  {displayMessages.length === 0 && (
                    <p className="text-sm text-[var(--color-text-tertiary)]">Messages will appear once a conversation starts.</p>
                  )}
                  {displayMessages.map((msg) => (
                    <div key={msg.id} className={cn("flex gap-3", msg.role === "user" ? "justify-end" : "justify-start")}
                    >
                      <div
                        className={cn(
                          "max-w-[80%] p-3 rounded-2xl",
                          msg.role === "user"
                            ? "bg-[var(--color-brand-accent)] text-white"
                            : msg.role === "system"
                              ? "bg-[var(--color-surface-subtle)] text-[var(--color-text-tertiary)] italic"
                              : "bg-[var(--color-surface-subtle)] text-[var(--color-text-primary)]",
                        )}
                      >
                        <div className="text-sm whitespace-pre-wrap">{msg.content}</div>
                        <div className="flex items-center gap-2 mt-1">
                          <span
                            className={cn(
                              "text-xs",
                              msg.role === "user" ? "text-indigo-200" : "text-[var(--color-text-tertiary)]",
                            )}
                          >
                            {formatClock(msg.createdAt)}
                          </span>
                          {msg.stageId && (
                            <span className="text-xs text-[var(--color-brand-accent)] font-medium">
                              • {STAGES.find((stage) => stage.id === msg.stageId)?.name}
                            </span>
                          )}
                        </div>
                      </div>
                    </div>
                  ))}
                </div>
              </div>

              <div className="px-10 py-6 border-t border-[var(--color-border-light)] bg-[var(--color-surface-subtle)]/50">
                <div className="flex items-center gap-3">
                  <button
                    onClick={handleNewConversation}
                    className="px-4 py-2 border border-[var(--color-border-accent)] text-[var(--color-text-secondary)] rounded-full hover:bg-[var(--color-surface-card)] transition-colors text-sm font-medium"
                    type="button"
                  >
                    New Dialog
                  </button>
                  <div className="flex-1 flex items-center gap-2 bg-[var(--color-surface-card)] border border-[var(--color-border-medium)] rounded-full px-4 py-2.5 focus-within:ring-2 focus-within:ring-[var(--color-brand-accent)] focus-within:border-[var(--color-brand-accent)]">
                    <input
                      type="text"
                      value={inputValue}
                      onChange={(event) => setInputValue(event.target.value)}
                      onKeyDown={(event) => {
                        if (event.key === "Enter") {
                          event.preventDefault()
                          handleSend()
                        }
                      }}
                      placeholder="Ask PathPilot about routes, tickets, configs…"
                      className="flex-1 outline-none text-sm text-[var(--color-text-primary)] placeholder:text-[var(--color-text-tertiary)]"
                      disabled={isStreaming}
                    />
                    <button className="p-1 hover:bg-[var(--color-surface-hover)] rounded-lg transition-colors" type="button">
                      <Paperclip className="w-4 h-4 text-[var(--color-text-tertiary)]" />
                    </button>
                  </div>
                  <button
                    onClick={handleSend}
                    disabled={!inputValue.trim() || isStreaming}
                    className="px-6 py-2.5 bg-gradient-to-r from-[var(--color-brand-primary)] to-[var(--color-brand-primary-light)] text-white rounded-full hover:opacity-90 transition-opacity font-medium text-sm disabled:opacity-50 disabled:cursor-not-allowed flex items-center gap-2"
                    type="button"
                  >
                    <Send className="w-4 h-4" />
                    Send
                  </button>
                </div>
              </div>

              <div className="px-10 py-4 border-t border-[var(--color-border-light)] flex items-center justify-between text-xs text-[var(--color-text-secondary)]">
                <div className="flex gap-6">
                  <span>Avg concurrency: {avgConcurrency ? `${avgConcurrency.toFixed(1)}x` : "--"}</span>
                  <span>Success rate: {successRate ? `${successRate.toFixed(1)}%` : "--"}</span>
                </div>
                <a
                  href="https://github.com/yn/pathpilot/blob/main/pp-cdx/AGENTS.md"
                  target="_blank"
                  rel="noreferrer"
                  className="text-[var(--color-brand-accent)] hover:underline flex items-center gap-1"
                >
                  <FileText className="w-3 h-3" />
                  AGENTS.md
                </a>
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>
  )
}
