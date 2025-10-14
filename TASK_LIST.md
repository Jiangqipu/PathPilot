# 任务清单（2025-10-14）

## 优先级 P0
1. **Geo 校验放宽与去硬编码**  
   - 涉及文件：`src/tool_runtime_coordinator.py`  
   - 目标：允许同一地级市/关联行政区的 POI 通过校验，并将匹配逻辑配置化，避免硬编码城市名单。
2. **Geo Fallback 结果写入与质量标注优化**  
   - 涉及文件：`src/tool_runtime_coordinator.py`、`src/slot_filler.py`  
   - 目标：为结构化过滤/LLM 兜底的结果设置可信度、来源标识和置信度阈值，并确保 session 上下文仅持久化高可信坐标。

## 优先级 P1
3. **补充 Geo 兜底单元测试**  
   - 涉及文件：`tests/test_geo_fallback.py`（新增）  
   - 目标：覆盖城市不完全匹配但名称/地址命中的场景，验证不会重复触发警告。
