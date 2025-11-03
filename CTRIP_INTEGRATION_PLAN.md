# 携程 MCP 酒店搜索集成方案

## 📋 携程 MCP 工具分析

### 工具1: `ctrip_document_search`
**功能**: 按省份搜索住宿标准详情，获取价格区间参考

**参数**:
- `keyword` (必填): 省份名称（如：河南、河北、北京）
- `limit` (可选): 返回结果数量，默认1

**用途**: 在搜索酒店前，可以先调用此工具获取该地区的价格标准，用于设置 `price_min` 和 `price_max`

### 工具2: `ctrip_hotel_search`
**功能**: 搜索酒店信息

**参数**:
- `city` (必填): 城市名称
- `check_in` (必填): 入住时间，格式 YYYY/MM/DD
- `check_out` (必填): 退房时间，格式 YYYY/MM/DD  
- `address` (可选): 具体地址/机场/火车站/酒店名称等关键词
- `price_min` (必填): 最低价格（元）
- `price_max` (必填): 最高价格（元）

## 🔄 参数映射关系

### 高德 → 携程参数映射

| 高德参数 | 携程参数 | 来源/转换 |
|---------|---------|----------|
| `keywords` | `address` | 直接映射（酒店名称、地点等） |
| `city` | `city` | 直接映射 |
| `location` (经纬度) | `address` | 需要通过 `amap__maps_geo` 反向解析为地址 |

### 缺失参数处理

携程工具需要但当前系统可能没有的参数：

1. **入住/退房日期** (`check_in`, `check_out`)
   - 来源：从 `slots.date` 或 `slots.target_date` 提取
   - 默认值：如果未提供，使用明天/后天作为示例
   - 格式转换：需要转换为 `YYYY/MM/DD` 格式

2. **价格区间** (`price_min`, `price_max`)
   - 策略1：先调用 `ctrip_document_search` 获取地区价格标准
   - 策略2：使用默认价格区间（如 100-1000 元）
   - 策略3：从用户查询中提取（如果提到价格）

## 📝 修改方案

### 方案A：完全替换（推荐用于测试阶段）
将所有酒店搜索替换为携程工具

### 方案B：并行支持（推荐用于生产）
- 保留高德工具作为备选
- 优先使用携程工具
- 可以配置开关控制

### 方案C：智能选择
- 根据查询条件选择：
  - 有明确日期 → 使用携程
  - 只有地点 → 使用高德（更灵活）

## 🔧 具体修改清单

### 1. 添加携程工具配置

#### `config/tool_commands.json`
添加两个新工具的完整定义

#### `config/tool_binding_rules.json`
添加参数绑定规则：
- `ctrip__hotel_search` 的参数来源映射
- `ctrip__document_search` 的参数来源映射

#### `config/tool_strategy.json`
将携程工具映射到 `hotel_search` 类型

### 2. 更新模板配置

#### `config/domain_templates.json`
在 `hotel` 部分添加携程工具的模板：
- 优先使用携程工具
- 处理日期和价格参数
- 可能需要先调用 `document_search` 获取价格标准

### 3. 参数转换逻辑

#### `src/slot_filler.py`
修改 `generate_plan` 方法：
- 提取日期信息并格式化
- 处理价格参数
- 生成携程工具调用

#### `src/tool_argument_binder.py` (如果存在)
添加参数转换器：
- 日期格式转换
- 价格区间处理
- 地址信息转换

### 4. UI 和日志

#### `src/callbacks.py`
添加携程工具的用户友好名称

#### `config/ui_metadata.json`
添加携程工具的描述

## ⚠️ 关键挑战

### 1. 日期处理
- 用户可能不提供日期
- 需要从上下文推断或使用默认值
- 日期格式转换（系统可能使用其他格式）

### 2. 价格区间
- 必须参数，但用户可能不提供
- 需要 `document_search` 作为前置步骤
- 或使用合理的默认值

### 3. 地址转换
- 如果只有经纬度，需要反向地理编码
- 或直接使用地点名称

## 💡 推荐实施步骤

### 阶段1：基础替换
1. 添加携程工具配置
2. 在模板中添加携程工具调用
3. 实现基础参数映射（日期、城市、地址）

### 阶段2：智能处理
1. 添加日期提取和默认值处理
2. 集成 `document_search` 获取价格标准
3. 完善参数绑定规则

### 阶段3：优化和回退
1. 添加错误处理
2. 保留高德工具作为备选
3. 性能优化

## 📊 参数映射示例

### 示例查询
```
"帮我找曲阜三孔景区附近有游泳池的酒店"
```

### 当前（高德）
```json
{
  "tool": "amap__maps_around_search",
  "args": {
    "keywords": "酒店 游泳池",
    "location": "116.994196,35.608196",
    "radius": "2500"
  }
}
```

### 目标（携程）
```json
{
  "tool": "ctrip__document_search",
  "args": {
    "keyword": "山东",
    "limit": 1
  }
},
{
  "tool": "ctrip__hotel_search",
  "args": {
    "city": "曲阜",
    "check_in": "2025/01/17",  // 需要从日期槽位提取或默认
    "check_out": "2025/01/18",
    "address": "三孔景区 游泳池",  // 从关键词转换
    "price_min": 100,  // 从document_search结果获取或默认
    "price_max": 1000
  }
}
```

