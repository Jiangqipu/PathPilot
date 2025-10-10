# 分支说明（截至当前）

本文件简要说明当前主要工作分支的用途与完成时间，便于快速了解进展与定位代码。

## main
- 用途：稳定基线分支，保持可运行状态。
- 完成时间：持续演进中（无固定完成时间）。
- 备注：新功能通常先在功能分支开发，经验证后再合并到该分支。

## feature/refactor-phase1
- 用途：第一阶段稳健性与泛化改造。
- 关键内容：
  - 预取配置化：`config/prefetch.json` 驱动 GEO/文本检索小批量预取与开关。
  - 详情补坐标链路：`maps_search_detail` 写入会话 `geo_cache`，公交调用前置校验（缺坐标则拒绝并尝试补齐）。
  - 自动追加 detail：`geo` 失败且 `text_search` 无坐标时自动追加 top-1 detail（可配置）。
  - 距离守卫（配置化）：对驾车/步行/骑行的超长距离进行阈值守卫，支持 `per_mode` 与 `mode_enabled`。
  - 公交守卫（默认关闭）：可选同城/最大距离限制，完全配置化。
- 最近完成时间：2025-10-10T19:24:39+08:00（a783b57）

## feature/remove-geo-heuristics
- 用途：移除地域特定的“地理常识校验（省份→省会/机构关键词）”与“城市纠偏/覆盖”，恢复中立与泛化，避免对 LLM 决策的硬约束。
- 关键内容：
  - 将 `src/langgraph_app.py` 与 `src/tool_runtime_coordinator.py` 中的常识校验改为直通（不再触发强制回退）。
  - 去除 `maps_geo` 的城市参数覆盖逻辑，保留原始 LLM 参数（仅做安全性校验）。
  - 编译与冒烟验证通过，其他功能不受影响。
- 最近完成时间：2025-10-10T19:50:40+08:00（f9677b7）

## 其他功能分支（列表）
以下分支存在但未在本说明中展开分析：
- architecture/planner-v1
- feature/city-normalization
- feature/domain-subgraphs
- feature/enhance-agent-from-c3b2e95
- feature/hotel-query-generalization
- feature/log-format-optimization
- feature/optimized-37acf18

如需对上述分支进行补充，请告知优先级与关注点。
