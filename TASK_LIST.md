# 任务清单 - 跨城行程自动触发携程酒店搜索

创建时间：2025-11-03
预计完成：2025-11-03

## 总体目标
在行程规划中，当检测到起讫为不同城市（两个及以上城市站点）时，自动触发携程酒店搜索与推荐；若用户明确表示“不需要住宿”，则不触发。此变更需保持配置驱动，避免硬编码，并与现有 LangGraph 并行子图调度兼容。

## 任务列表

### 高优先级
- [x] 规则：新增“不要住宿”触发词配置
  - 涉及文件：`config/intent_rules.json`
  - 预期效果：可通过配置更新否定词，无需改代码
- [x] 注册器：Exposure `no_accommodation_triggers`
  - 涉及文件：`src/rules_registry.py`
  - 预期效果：其他模块可读取否定词列表
- [x] 计划生成：SlotFiller 标注 `no_accommodation` 槽并在跨城/旅行场景下自动加入酒店搜索
  - 涉及文件：`src/slot_filler.py`
  - 预期效果：跨城行程自动添加 `hotel_search` 计划（若未否定）
- [x] 子图任务：跨城+未否定也触发携程搜索
  - 涉及文件：`src/graph/task_factories.py`
  - 预期效果：即便无“酒店”关键词，也能在跨城时调用 `ctrip__hotel_search`
- [x] 计划修剪：仅在明确否定住宿时才跳过酒店搜索
  - 涉及文件：`src/langgraph_app.py`
  - 预期效果：不再因为用户未提“酒店”而裁剪酒店搜索

### 中优先级
- [ ] 用例补充：新增跨城且未提酒店关键词的触发测试
  - 涉及文件：`tests/`（按需）
  - 预期效果：保障回归

## 完成记录
- [x] 新增配置与读取接口 - 完成时间：2025-11-03  
  - 实际修改：`config/intent_rules.json`、`src/rules_registry.py`
- [x] 计划与任务触发逻辑调整 - 完成时间：2025-11-03  
  - 实际修改：`src/slot_filler.py`、`src/graph/task_factories.py`、`src/langgraph_app.py`

