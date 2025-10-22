"use client"

import { useCallback, useEffect, useMemo, useRef, useState } from "react"
import { ChevronDown, ChevronUp, Loader2, Plus, Send } from "lucide-react"

import { HistoryRail } from "@/components/ui/history-rail"
import { useLangGraphSession } from "@/hooks/useLangGraphSession"
import { STAGES } from "@/lib/constants"
import { cn } from "@/lib/utils"
import { DomainOutput, HistoryItem, Message, StageId, StageStatus, TimelineEvent } from "@/lib/types"

const API_BASE = process.env.NEXT_PUBLIC_API_BASE ?? "http://127.0.0.1:8090"

const STAGE_STATUS_LABEL: Record<StageStatus, string> = {
  pending: "待执行",
  current: "执行中",
  completed: "已完成",
}

const STAGE_STATUS_BADGE: Record<StageStatus, string> = {
  pending: "border border-dashed border-[#d5d9eb] text-[#7b86aa] bg-white/60",
  current: "bg-[#eef1ff] text-[#4f46e5]",
  completed: "bg-[#e6f5ed] text-[#1f7a4d]",
}

const STAGE_STATUS_INDICATOR: Record<StageStatus, string> = {
  pending: "bg-[#c7cee3]",
  current: "bg-[#4f46e5]",
  completed: "bg-[#1f7a4d]",
}

const TASK_STATUS_LABELS: Record<string, string> = {
  Success: "执行完成",
  Running: "正在执行",
  Warning: "需关注",
  Failed: "执行失败",
}

const TASK_STATUS_CLASSNAME: Record<string, string> = {
  Success: "bg-[#e6f5ed] text-[#1f7a4d]",
  Running: "bg-[#eef1ff] text-[#4f46e5]",
  Warning: "bg-[#fff4e5] text-[#c27803]",
  Failed: "bg-[#ffeaea] text-[#d14343]",
}

const formatClock = (value?: string) => {
  if (!value) return null
  try {
    const date = new Date(value)
    if (!Number.isNaN(date.getTime())) {
      return date.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })
    }
  } catch {
    /* noop */
  }
  return null
}

const extractNextStep = (detail?: Record<string, unknown>): string | null => {
  if (!detail) return null
  const next = detail.next_step ?? detail.next ?? detail.nextStage
  return typeof next === "string" && next.trim().length > 0 ? next : null
}

const latestAssistantMessage = (messages: Message[]) => {
  for (let i = messages.length - 1; i >= 0; i--) {
    if (messages[i].role === "assistant") {
      return messages[i]
    }
  }
  return null
}

const isStageMatch = (event: TimelineEvent, stage: StageId) => {
  if (event.stageId === stage) return true
  const stageId = event.detail && typeof event.detail.stage_id === "string" ? event.detail.stage_id : undefined
  return stageId === stage
}

const padNumber = (value: number) => (value < 10 ? `0${value}` : `${value}`)

export default function PathPilotConsole() {
  const [isHistoryCollapsed, setHistoryCollapsed] = useState(false)
  const [stagesExpanded, setStagesExpanded] = useState(false)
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
  })

  const resolveModelLabel = useCallback(
    (name: string) => models.find((m) => m.name === name)?.display_name ?? "后端默认",
    [models],
  )

  useEffect(() => {
    return () => {
      eventSourceRef.current?.close()
      eventSourceRef.current = null
    }
  }, [])

  const viewedRun: HistoryItem | null = useMemo(() => {
    if (viewRunId) return history.find((run) => run.id === viewRunId) ?? null
    if (currentRunId) return history.find((run) => run.id === currentRunId) ?? null
    return history[0] ?? null
  }, [history, viewRunId, currentRunId])

  const displayStageSnapshot = viewedRun ? viewedRun.stageSnapshot : liveStageSnapshot
  const displayTimeline: TimelineEvent[] = viewedRun ? viewedRun.timeline : liveTimeline
  const displayOutputs: DomainOutput[] = viewedRun ? viewedRun.outputs : liveOutputs
  const displayMessages: Message[] = viewedRun ? viewedRun.messages : liveMessages
  const displayStatus = viewedRun ? viewedRun.status : isStreaming ? "Running" : "Success"
  const displayModel = viewedRun ? viewedRun.model : resolveModelLabel(currentModelName)
  const displayDomains = viewedRun ? viewedRun.domains : currentDomains

  const currentQuestion = useMemo(() => {
    if (viewedRun?.title) return viewedRun.title
    const userMessages = displayMessages.filter((message) => message.role === "user")
    if (userMessages.length > 0) {
      return userMessages[userMessages.length - 1].content
    }
    return "请输入要探索的问题"
  }, [viewedRun, displayMessages])

  const assistantMessage = useMemo(() => latestAssistantMessage(displayMessages), [displayMessages])

  const stageBroadcast = useMemo(() => {
    return STAGES.map((stage, index) => {
      const status = displayStageSnapshot[stage.id] ?? "pending"
      const latestEvent = [...displayTimeline].reverse().find((event) => isStageMatch(event, stage.id))
      const summary = latestEvent?.event ?? stage.description
      const nextStep = extractNextStep(latestEvent?.detail)
      const timestamp = formatClock(latestEvent?.timestamp)
      return {
        stageId: stage.id,
        order: padNumber(index + 1),
        title: stage.name,
        status,
        statusLabel: STAGE_STATUS_LABEL[status],
        summary,
        nextStep,
        timestamp,
      }
    })
  }, [displayStageSnapshot, displayTimeline])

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
    const runId = await startRun(trimmed, modelLabel)
    setViewRunId(runId)
    await connectStream(trimmed)
  }, [connectStream, currentModelName, inputValue, isStreaming, resolveModelLabel, startRun])

  const handleSelectRun = useCallback((run: HistoryItem) => {
    setViewRunId(run.id)
    eventSourceRef.current?.close()
    eventSourceRef.current = null
  }, [])

  const handleNewTopic = useCallback(async () => {
    eventSourceRef.current?.close()
    eventSourceRef.current = null
    setInputValue("")
    setViewRunId(null)
    resetSession()
    await ensureSession().catch((error) => console.error("[PathPilot] ensure session", error))
  }, [ensureSession, resetSession])

  const limitedStages = stagesExpanded ? stageBroadcast : stageBroadcast.slice(0, 4)

  return (
    <div className="min-h-screen bg-[#f4f6fb] py-12">
      <div className="relative mx-auto flex max-w-[1400px] gap-8 px-8">
        <HistoryRail
          collapsed={isHistoryCollapsed}
          onToggle={() => setHistoryCollapsed((prev) => !prev)}
          history={history}
          selectedId={viewRunId ?? currentRunId}
          onSelect={handleSelectRun}
        />

        <main className="flex-1 space-y-8">
          <section className="rounded-[32px] border border-[#e0e4f2] bg-white px-10 pb-10 pt-8 shadow-[0_28px_60px_-48px_rgba(46,62,102,0.45)]">
            <header className="flex flex-wrap items-start justify-between gap-6 border-b border-[#eef1f9] pb-6">
              <div>
                <p className="text-[11px] uppercase tracking-[0.3em] text-neutral-400">项目标题</p>
                <h1 className="mt-3 text-[30px] font-semibold text-neutral-900">PathPilot 检索控制台</h1>
              </div>
              <div className="flex flex-col items-end gap-2 text-xs text-neutral-600">
                <span>
                  模型：{" "}
                  <span className="font-medium text-neutral-800">
                    {modelLoading ? "加载中..." : displayModel}
                  </span>
                </span>
                <span>
                  协同域：{" "}
                  {displayDomains.length > 0 ? (
                    <span className="font-medium text-neutral-800">{displayDomains.join(" / ")}</span>
                  ) : (
                    <span className="text-neutral-500">待识别</span>
                  )}
                </span>
                <span>
                  状态：<span className="font-medium text-neutral-700">{TASK_STATUS_LABELS[displayStatus] ?? "待启动"}</span>
                </span>
              </div>
            </header>
            <div className="mt-6 space-y-3">
              <p className="text-xs font-medium text-neutral-600">问题</p>
              <div className="rounded-3xl bg-[#f8f9ff] px-6 py-5 text-sm leading-relaxed text-neutral-900 shadow-inner shadow-black/5">
                {currentQuestion}
              </div>
            </div>
          </section>

          <section className="rounded-[32px] border border-[#e4e7f3] bg-white px-10 py-8 shadow-[0_28px_60px_-48px_rgba(46,62,102,0.45)]">
            <div className="flex flex-wrap items-center justify-between gap-4 border-b border-[#eef1f9] pb-4">
              <div>
                <h2 className="text-lg font-semibold text-neutral-900">阶段进度播报</h2>
                <p className="text-xs text-neutral-500">实时追踪 LangGraph 节点的执行状态</p>
              </div>
              <span
                className={cn(
                  "rounded-full px-3 py-1 text-xs font-medium",
                  TASK_STATUS_CLASSNAME[displayStatus] ?? TASK_STATUS_CLASSNAME.Success,
                )}
              >
                {TASK_STATUS_LABELS[displayStatus] ?? "执行完成"}
              </span>
            </div>

            <div className="mt-6">
              <div className="flex items-center justify-between">
                <h3 className="text-sm font-semibold text-neutral-700">执行阶段</h3>
                <button
                  type="button"
                  onClick={() => setStagesExpanded((prev) => !prev)}
                  className="flex items-center gap-1 text-xs text-neutral-500 transition hover:text-neutral-700"
                >
                  {stagesExpanded ? (
                    <>
                      收起 <ChevronUp className="h-3 w-3" />
                    </>
                  ) : (
                    <>
                      展开全部 ({stageBroadcast.length}) <ChevronDown className="h-3 w-3" />
                    </>
                  )}
                </button>
              </div>

              <div
                className={cn(
                  "mt-4 space-y-4 overflow-hidden transition-all",
                  stagesExpanded ? "max-h-[520px]" : "max-h-[220px]",
                )}
              >
                {limitedStages.map((stage) => (
                  <div
                    key={stage.stageId}
                    className={cn(
                      "rounded-3xl border border-[#ebedf6] bg-[#f9faff] px-5 py-4 transition",
                      stage.status === "current" &&
                        "border-[#c7d2fe] bg-white shadow-[0_18px_40px_-32px_rgba(79,70,229,0.45)]",
                    )}
                  >
                    <div className="flex flex-wrap items-center justify-between gap-3">
                      <div className="flex items-center gap-3">
                        <span className="text-sm font-semibold text-neutral-800">
                          #{stage.order} {stage.title}
                        </span>
                        <span
                          className={cn(
                            "inline-flex items-center gap-2 rounded-full px-3 py-1 text-[11px] font-medium tracking-wide",
                            STAGE_STATUS_BADGE[stage.status],
                          )}
                        >
                          <span className={cn("h-2.5 w-2.5 rounded-full", STAGE_STATUS_INDICATOR[stage.status])} />
                          {stage.statusLabel}
                        </span>
                      </div>
                      {stage.timestamp && <span className="text-xs text-neutral-400">{stage.timestamp}</span>}
                    </div>
                    <div className="mt-3 space-y-2 text-sm leading-relaxed text-neutral-700">
                      <p>
                        <span className="font-medium text-neutral-600">播报：</span>
                        <span className="whitespace-pre-wrap">{stage.summary}</span>
                      </p>
                      <p className="text-xs text-neutral-500">
                        <span className="font-medium text-neutral-500">下一步：</span>
                        {stage.nextStep ?? "等待系统调度下一阶段"}
                      </p>
                    </div>
                  </div>
                ))}
              </div>
            </div>

            <div className="mt-8 rounded-3xl border border-[#eef1f9] bg-[#f8f9ff] px-5 py-4 text-sm text-neutral-600">
              当前阶段播报已显示，如需查看全部节点事件，可在边栏选择历史记录或展开「完整日志」。
            </div>
          </section>

          <section className="rounded-[32px] border border-[#e4e7f3] bg-white px-10 py-8 shadow-[0_28px_60px_-48px_rgba(46,62,102,0.45)]">
            <div className="flex items-start justify-between border-b border-[#eef1f9] pb-4">
              <h2 className="text-lg font-semibold text-neutral-900">答案</h2>
              <span className="text-xs text-neutral-400">
                {assistantMessage ? formatClock(assistantMessage.createdAt) ?? "" : "等待生成"}
              </span>
            </div>
            <div className="mt-6 space-y-3 text-sm leading-relaxed text-neutral-800">
              {displayMessages.length === 0 ? (
                <p className="rounded-2xl bg-[#f7f8fc] px-5 py-6 text-neutral-500">
                  PathPilot 会在此输出最终答案与关键解释。
                </p>
              ) : (
                displayMessages.map((message) => (
                  <div
                    key={message.id}
                    className={cn(
                      "flex",
                      message.role === "user" ? "justify-end" : "justify-start",
                    )}
                  >
                    <div
                      className={cn(
                        "max-w-[80%] rounded-2xl px-5 py-4 shadow-sm",
                        message.role === "user"
                          ? "bg-gradient-to-r from-[#99a2ff] to-[#7a85ff] text-white"
                          : message.role === "assistant"
                            ? "bg-[#f7f8fc] text-neutral-800"
                            : "bg-[#f7f8fc] text-neutral-500 italic",
                      )}
                    >
                      <p className="whitespace-pre-wrap">{message.content}</p>
                      <div className="mt-3 flex items-center gap-2 text-xs text-neutral-400">
                        <span>{formatClock(message.createdAt)}</span>
                        {message.stageId && (
                          <span className="font-medium text-neutral-500">
                            {STAGES.find((stage) => stage.id === message.stageId)?.name}
                          </span>
                        )}
                      </div>
                    </div>
                  </div>
                ))
              )}
            </div>
          </section>

          <section className="rounded-[32px] border border-[#e4e7f3] bg-white px-10 py-8 shadow-[0_28px_60px_-48px_rgba(46,62,102,0.45)]">
            <div className="flex items-start justify-between border-b border-[#eef1f9] pb-4">
              <h2 className="text-lg font-semibold text-neutral-900">整理结果</h2>
              <span className="text-xs text-neutral-400">
                {displayOutputs.length > 0 ? "已汇总领域输出" : "等待工具链执行"}
              </span>
            </div>
            <div className="mt-6 space-y-4 text-sm leading-relaxed text-neutral-800">
              {displayOutputs.length === 0 ? (
                <p className="rounded-2xl bg-[#f7f8fc] px-5 py-6 text-neutral-500">
                  工具执行完成后，这里将展示按领域聚合的摘要与使用到的工具。
                </p>
              ) : (
                displayOutputs.map((output) => (
                  <div key={output.id} className="rounded-2xl border border-[#eef1f9] px-5 py-4">
                    <div className="flex items-center justify-between">
                      <h3 className="text-sm font-semibold text-neutral-800">{output.domain}</h3>
                      <span
                        className={cn(
                          "rounded-full px-3 py-1 text-[12px] font-medium",
                          output.source === "MCP"
                            ? "bg-[#ecf3ff] text-[#3f51b5]"
                            : "bg-[#f1eaff] text-[#5b3cc4]",
                        )}
                      >
                        {output.source}
                      </span>
                    </div>
                    <p className="mt-3 whitespace-pre-wrap text-neutral-700">{output.summary}</p>
                    {output.detail && (
                      <p className="mt-2 text-xs whitespace-pre-wrap text-neutral-500">{output.detail}</p>
                    )}
                    {output.tools.length > 0 && (
                      <div className="mt-3 flex flex-wrap gap-2 text-[12px] text-neutral-500">
                        {output.tools.map((tool) => (
                          <span key={tool} className="rounded-full bg-[#f1f2fb] px-3 py-1 font-mono">
                            {tool}
                          </span>
                        ))}
                      </div>
                    )}
                  </div>
                ))
              )}
            </div>
          </section>

          <footer className="sticky bottom-8 rounded-[32px] border border-[#e0e4f2] bg-white px-8 py-6 shadow-[0_24px_48px_-40px_rgba(46,62,102,0.35)]">
            <div className="flex flex-col gap-4 md:flex-row md:items-center">
              <button
                type="button"
                onClick={handleNewTopic}
                className="inline-flex items-center gap-2 self-start rounded-full border border-[#d9def0] px-4 py-2 text-sm font-medium text-neutral-600 transition hover:bg-[#f4f6fb]"
              >
                <Plus className="h-4 w-4" />
                新话题
              </button>
              <div className="flex w-full items-center gap-3">
                <div className="flex-1 rounded-full border border-[#d9def0] bg-white px-4 py-2.5 focus-within:border-[#4f46e5] focus-within:ring-2 focus-within:ring-[#4f46e5]/30">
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
                    placeholder="输入新的任务，例如“规划郑州至南阳的一日往返行程”"
                    className="w-full border-none bg-transparent text-sm text-neutral-800 outline-none placeholder:text-neutral-400"
                    disabled={isStreaming}
                  />
                </div>
                <button
                  type="button"
                  onClick={handleSend}
                  disabled={!inputValue.trim() || isStreaming}
                  className="inline-flex items-center gap-2 rounded-full bg-gradient-to-r from-[#7c82ff] to-[#5f67ff] px-6 py-2.5 text-sm font-medium text-white transition hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-40"
                >
                  {isStreaming ? <Loader2 className="h-4 w-4 animate-spin" /> : <Send className="h-4 w-4" />}
                  发送
                </button>
              </div>
            </div>
          </footer>
        </main>
      </div>
    </div>
  )
}
