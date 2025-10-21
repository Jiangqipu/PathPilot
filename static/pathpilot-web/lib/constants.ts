import { StageDefinition } from "@/lib/types"

export const STAGES: StageDefinition[] = [
  {
    id: "intent_analysis",
    name: "Intent Analysis",
    description: "Extracts user intent and classifies query type",
  },
  {
    id: "context_resolver",
    name: "Context Resolver",
    description: "Resolves cached context and session state",
  },
  {
    id: "domain_orchestrator",
    name: "Domain Orchestrator",
    description: "Routes tasks into ParallelDomainOrchestrator for concurrent subgraphs",
  },
  {
    id: "tool_execution",
    name: "Tool Execution",
    description: "Invokes domain-specific tools and APIs",
  },
  {
    id: "validator",
    name: "Validator",
    description: "Validates responses and checks data integrity",
  },
  {
    id: "stagnation_check",
    name: "Stagnation Check",
    description: "Detects loops and ensures progress",
  },
]

