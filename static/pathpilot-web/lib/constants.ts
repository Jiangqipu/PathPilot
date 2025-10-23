import { StageDefinition } from "@/lib/types"

export const STAGES: StageDefinition[] = [
  {
    id: "intent_analysis",
    name: "意图解析",
    description: "拆解用户问题，识别任务类型与关键要素",
  },
  {
    id: "context_resolver",
    name: "上下文处理",
    description: "恢复历史上下文，补全约束信息",
  },
  {
    id: "domain_orchestrator",
    name: "方案编排",
    description: "选择领域子图并规划并行执行策略",
  },
  {
    id: "tool_execution",
    name: "工具执行",
    description: "调用 MCP / API 工具获取实时数据",
  },
  {
    id: "validator",
    name: "结果验证",
    description: "校验响应完整性并整理输出",
  },
  {
    id: "stagnation_check",
    name: "停滞检测",
    description: "监测循环风险并触发修复策略",
  },
]
