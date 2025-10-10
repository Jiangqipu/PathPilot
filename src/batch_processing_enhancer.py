import json
import asyncio
import re
from typing import Dict, Any, List, Optional, Tuple, Set
from langchain_core.messages import BaseMessage, AIMessage, ToolMessage
from langchain_core.messages.tool import ToolCall

class BatchProcessingPattern:
    """批量处理模式定义"""
    def __init__(self, 
                 trigger_tool: str,
                 batch_field: str, 
                 identifier_field: str,
                 detail_tool: str,
                 max_batch_size: int = 10,
                 priority_keywords: List[str] = None):
        self.trigger_tool = trigger_tool
        self.batch_field = batch_field
        self.identifier_field = identifier_field
        self.detail_tool = detail_tool
        self.max_batch_size = max_batch_size
        self.priority_keywords = priority_keywords or []

class BatchProcessingEnhancer:
    """批量处理增强器 - 为各种MCP服务提供智能批量处理能力
    - 接入 config/prefetch.json 的 detail 配置（enabled/top_n）
    - 通过 top_n 限制批量详情数量（不超过各模式 max_batch_size）
    """
    
    def __init__(self):
        self.patterns = self._initialize_patterns()
        # 加载可选的预取配置（失败时回退为空配置）
        self._prefetch_cfg: Dict[str, Any] = {}
        try:
            import os, json
            cfg_path = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'config', 'prefetch.json'))
            if os.path.exists(cfg_path):
                with open(cfg_path, 'r', encoding='utf-8') as f:
                    self._prefetch_cfg = json.load(f) or {}
        except Exception:
            self._prefetch_cfg = {}
        
    def _initialize_patterns(self) -> List[BatchProcessingPattern]:
        """初始化批量处理模式 - 可扩展到更多MCP服务"""
        return [
            BatchProcessingPattern(
                trigger_tool="amap__maps_around_search",
                batch_field="pois", 
                identifier_field="id",
                detail_tool="amap__maps_search_detail",
                max_batch_size=8,
                priority_keywords=["酒店", "宾馆", "度假村", "民宿"]
            ),
            BatchProcessingPattern(
                trigger_tool="amap__maps_text_search", 
                batch_field="pois",
                identifier_field="id", 
                detail_tool="amap__maps_search_detail",
                max_batch_size=6,
                priority_keywords=["景区", "医院", "学校", "商场"]
            ),
        ]
    
    def should_enable_batch_processing(self, tool_messages: List[ToolMessage]) -> Tuple[bool, Optional[BatchProcessingPattern], List[Dict]]:
        """判断是否应该启用批量处理"""
        if not tool_messages:
            return False, None, []
            
        last_tool_message = tool_messages[-1]
        tool_name = getattr(last_tool_message, "name", "")
        
        matching_pattern = None
        for pattern in self.patterns:
            if tool_name == pattern.trigger_tool:
                matching_pattern = pattern
                break
                
        if not matching_pattern:
            return False, None, []
        
        try:
            content = json.loads(last_tool_message.content)
            if not content.get("success", False):
                return False, None, []
                
            result = content.get("result", {})
            batch_data = result.get(matching_pattern.batch_field, [])
            
            if not isinstance(batch_data, list) or len(batch_data) < 2:
                return False, None, []
                
            # detail 预取开关与上限
            detail_cfg = (self._prefetch_cfg.get('detail') or {})
            if not detail_cfg.get('enabled', True):
                return False, None, []
            try:
                top_n = int((detail_cfg.get('top_n', 3) or 3))
            except Exception:
                top_n = 3
            limit = max(1, min(matching_pattern.max_batch_size, top_n))
            batch_data = batch_data[:limit]
            return True, matching_pattern, batch_data
            
        except (json.JSONDecodeError, AttributeError, KeyError):
            return False, None, []
    
    def generate_batch_tool_calls(self, pattern: BatchProcessingPattern, batch_data: List[Dict], user_query: str = "") -> List[ToolCall]:
        """生成批量工具调用"""
        tool_calls = []
        sorted_data = self._prioritize_batch_data(batch_data, pattern, user_query)
        
        for i, item in enumerate(sorted_data):
            identifier_value = item.get(pattern.identifier_field)
            if identifier_value:
                tool_call = ToolCall(
                    name=pattern.detail_tool,
                    args={pattern.identifier_field: identifier_value},
                    id=f"batch_{pattern.detail_tool}_{i}_{identifier_value}"
                )
                tool_calls.append(tool_call)
                
        return tool_calls
    
    def _prioritize_batch_data(self, batch_data: List[Dict], pattern: BatchProcessingPattern, user_query: str) -> List[Dict]:
        """智能优先级排序"""
        def calculate_priority(item: Dict) -> Tuple[int, str]:
            base_priority = 0
            item_text = str(item).lower()
            user_query_lower = user_query.lower()
            
            if user_query:
                query_keywords = re.findall(r"[\u4e00-\u9fa5a-zA-Z0-9]+", user_query_lower)
                for keyword in query_keywords:
                    if keyword in item_text:
                        base_priority += 100
                        
            for keyword in pattern.priority_keywords:
                if keyword in item_text:
                    base_priority += 50
                    
            rating = item.get("rating", "")
            if rating:
                try:
                    rating_num = float(rating)
                    base_priority += int(rating_num * 10)
                except:
                    pass
                    
            name = item.get("name", "")
            if len(name) < 20:
                base_priority += 5
                
            return (-base_priority, name)
            
        return sorted(batch_data, key=calculate_priority)
