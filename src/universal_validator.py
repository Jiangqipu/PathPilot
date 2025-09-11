"""
通用结果验证和选择系统 - 完全工具无关、地点无关的验证框架
符合强泛化性原则，适用于任何MCP工具和任何查询类型
"""
import json
import re
import asyncio
from typing import Dict, List, Any, Optional, Tuple, Union
from dataclasses import dataclass
from pathlib import Path
import os

@dataclass
class ValidationResult:
    """验证结果数据类"""
    is_valid: bool
    confidence: float
    issues: List[str]
    suggestions: List[str]
    selected_result: Optional[Any] = None
    selection_reason: str = ""

@dataclass 
class QueryContext:
    """查询上下文信息"""
    original_query: str
    tool_name: str
    tool_args: Dict[str, Any]
    previous_results: List[Any]
    conversation_history: List[Any]

class BaseValidationStrategy:
    """验证策略基类"""
    
    def __init__(self, config: Dict[str, Any]):
        self.config = config
    
    async def validate_result(self, result: Any, context: QueryContext) -> ValidationResult:
        """验证单个结果 - 子类需要实现"""
        raise NotImplementedError
    
    def extract_features(self, result: Any) -> Dict[str, Any]:
        """通用特征提取 - 适配不同结果格式"""
        features = {}
        
        if isinstance(result, dict):
            # 提取文本内容
            text_fields = self._extract_text_fields(result)
            features['text_content'] = text_fields
            
            # 提取数值字段
            numeric_fields = self._extract_numeric_fields(result)
            features['numeric_data'] = numeric_fields
            
            # 提取结构信息
            features['structure_info'] = {
                'field_count': len(result),
                'nested_levels': self._count_nesting_levels(result),
                'data_types': self._get_field_types(result)
            }
        
        return features
    
    def _extract_text_fields(self, data: Any, prefix: str = "") -> Dict[str, str]:
        """递归提取所有文本字段"""
        text_fields = {}
        
        if isinstance(data, dict):
            for key, value in data.items():
                full_key = f"{prefix}.{key}" if prefix else key
                if isinstance(value, str):
                    text_fields[full_key] = value
                elif isinstance(value, (dict, list)):
                    text_fields.update(self._extract_text_fields(value, full_key))
        elif isinstance(data, list):
            for i, item in enumerate(data):
                full_key = f"{prefix}[{i}]" if prefix else f"[{i}]"
                text_fields.update(self._extract_text_fields(item, full_key))
        
        return text_fields
    
    def _extract_numeric_fields(self, data: Any) -> Dict[str, Union[int, float]]:
        """递归提取所有数值字段"""
        numeric_fields = {}
        
        def extract_recursive(obj, path=""):
            if isinstance(obj, dict):
                for key, value in obj.items():
                    current_path = f"{path}.{key}" if path else key
                    if isinstance(value, (int, float)):
                        numeric_fields[current_path] = value
                    elif isinstance(value, (dict, list)):
                        extract_recursive(value, current_path)
            elif isinstance(obj, list):
                for i, item in enumerate(obj):
                    current_path = f"{path}[{i}]" if path else f"[{i}]"
                    extract_recursive(item, current_path)
        
        extract_recursive(data)
        return numeric_fields
    
    def _count_nesting_levels(self, data: Any, current_level: int = 0) -> int:
        """计算数据嵌套层级"""
        max_level = current_level
        
        if isinstance(data, dict):
            for value in data.values():
                if isinstance(value, (dict, list)):
                    level = self._count_nesting_levels(value, current_level + 1)
                    max_level = max(max_level, level)
        elif isinstance(data, list):
            for item in data:
                if isinstance(item, (dict, list)):
                    level = self._count_nesting_levels(item, current_level + 1)
                    max_level = max(max_level, level)
        
        return max_level
    
    def _get_field_types(self, data: Dict[str, Any]) -> Dict[str, str]:
        """获取字段类型映射"""
        field_types = {}
        for key, value in data.items():
            field_types[key] = type(value).__name__
        return field_types

class GeographicValidationStrategy(BaseValidationStrategy):
    """地理位置验证策略 - 通用于任何地理工具"""
    
    async def validate_result(self, result: Any, context: QueryContext) -> ValidationResult:
        """验证地理查询结果"""
        issues = []
        suggestions = []
        
        # 提取地理特征（通用方法）
        geo_features = self._extract_geographic_features(result)
        query_features = self._extract_query_geographic_features(context.original_query)
        
        # 多维度验证
        validations = await self._perform_geographic_validations(geo_features, query_features, context)
        
        # 计算整体置信度
        confidence = sum(validations.values()) / len(validations) if validations else 0.5
        
        # 生成问题和建议
        if confidence < self.config.get('confidence_threshold', 0.7):
            issues.append("地理位置匹配度较低")
            suggestions.append("建议使用文本搜索验证结果")
            
        if validations.get('location_consistency', 0) < 0.5:
            issues.append("位置层级一致性检查失败")
            suggestions.append("建议验证行政区划信息")
        
        return ValidationResult(
            is_valid=confidence >= self.config.get('confidence_threshold', 0.7),
            confidence=confidence,
            issues=issues,
            suggestions=suggestions
        )
    
    def _extract_geographic_features(self, result: Any) -> Dict[str, Any]:
        """通用地理特征提取"""
        features = {
            'locations': [],
            'coordinates': [],
            'administrative_levels': [],
            'addresses': []
        }
        
        # 通过关键词模式匹配提取地理信息
        text_fields = self._extract_text_fields(result)
        numeric_fields = self._extract_numeric_fields(result)
        
        # 提取位置名称
        location_patterns = [
            r'[一-龥]{2,10}[市县区镇乡街道]',  # 中文地名
            r'[一-龥]{2,6}[省市区]',
            r'[一-龥]+[路街道大道]'
        ]
        
        for field_name, text_value in text_fields.items():
            for pattern in location_patterns:
                matches = re.findall(pattern, text_value)
                features['locations'].extend(matches)
        
        # 提取坐标信息
        coordinate_fields = ['longitude', 'latitude', 'lng', 'lat', 'x', 'y']
        for field_name, numeric_value in numeric_fields.items():
            field_lower = field_name.lower()
            if any(coord_field in field_lower for coord_field in coordinate_fields):
                features['coordinates'].append((field_name, numeric_value))
        
        # 提取地址信息
        address_keywords = ['address', 'addr', 'location', 'place', 'district', 'city', 'province']
        for field_name, text_value in text_fields.items():
            field_lower = field_name.lower()
            if any(keyword in field_lower for keyword in address_keywords):
                features['addresses'].append(text_value)
        
        return features
    
    def _extract_query_geographic_features(self, query: str) -> Dict[str, Any]:
        """从查询中提取地理特征"""
        features = {
            'mentioned_locations': [],
            'location_indicators': []
        }
        
        # 地名识别模式
        location_patterns = [
            r'[一-龥]{2,10}[市县区镇乡]',
            r'[一-龥]{2,6}省',
            r'[一-龥]+[路街道大道]'
        ]
        
        for pattern in location_patterns:
            matches = re.findall(pattern, query)
            features['mentioned_locations'].extend(matches)
        
        # 位置指示词
        location_indicators = ['在', '到', '从', '位于', '附近', '周边']
        for indicator in location_indicators:
            if indicator in query:
                features['location_indicators'].append(indicator)
        
        return features
    
    async def _perform_geographic_validations(self, geo_features: Dict, query_features: Dict, context: QueryContext) -> Dict[str, float]:
        """执行地理验证"""
        validations = {}
        
        # 位置一致性验证
        location_score = self._validate_location_consistency(geo_features, query_features)
        validations['location_consistency'] = location_score
        
        # 坐标合理性验证
        coord_score = self._validate_coordinates(geo_features)
        validations['coordinate_plausibility'] = coord_score
        
        # 地址完整性验证
        address_score = self._validate_address_completeness(geo_features)
        validations['address_completeness'] = address_score
        
        # 调试输出（可选）
        # print(f"  -> 🔍 地理验证详情: 位置一致性={location_score:.3f}, 坐标合理性={coord_score:.3f}, 地址完整性={address_score:.3f}")
        
        return validations
    
    def _validate_location_consistency(self, geo_features: Dict, query_features: Dict) -> float:
        """验证位置一致性"""
        mentioned_locations = query_features.get('mentioned_locations', [])
        result_locations = geo_features.get('locations', [])
        
        if not mentioned_locations or not result_locations:
            return 0.5  # 无法判断时返回中性分数
        
        # 计算位置名称匹配度
        matches = 0
        for mentioned in mentioned_locations:
            mentioned_clean = mentioned.replace('市', '').replace('县', '').replace('区', '')
            for result_loc in result_locations:
                if mentioned_clean in result_loc or result_loc in mentioned_clean:
                    matches += 1
                    break
        
        return min(matches / len(mentioned_locations), 1.0)
    
    def _validate_coordinates(self, geo_features: Dict) -> float:
        """验证坐标合理性"""
        coordinates = geo_features.get('coordinates', [])
        
        if not coordinates:
            return 0.7  # 没有坐标时返回较高分数（不扣分）
        
        valid_coords = 0
        total_coords = len(coordinates)
        
        for field_name, value in coordinates:
            # 基本坐标范围检查
            field_lower = field_name.lower()
            if 'lat' in field_lower or 'y' in field_lower:
                # 纬度范围检查 (-90 到 90)
                if -90 <= value <= 90:
                    valid_coords += 1
            elif 'lng' in field_lower or 'lon' in field_lower or 'x' in field_lower:
                # 经度范围检查 (-180 到 180)
                if -180 <= value <= 180:
                    valid_coords += 1
            else:
                # 未知坐标类型，给予中性分数
                valid_coords += 0.5
        
        return valid_coords / total_coords if total_coords > 0 else 1.0
    
    def _validate_address_completeness(self, geo_features: Dict) -> float:
        """验证地址完整性"""
        addresses = geo_features.get('addresses', [])
        
        if not addresses:
            return 0.6  # 无地址时返回中等分数
        
        completeness_score = 0
        for address in addresses:
            score = 0
            # 检查地址组成要素
            if re.search(r'[省直辖市]', address):
                score += 0.2
            if re.search(r'[市县区]', address):
                score += 0.3
            if re.search(r'[街道路]', address):
                score += 0.3
            if len(address) > 10:  # 地址长度合理
                score += 0.2
            
            completeness_score = max(completeness_score, score)
        
        return min(completeness_score, 1.0)

class EntityValidationStrategy(BaseValidationStrategy):
    """实体验证策略 - 通用于任何实体类工具"""
    
    async def validate_result(self, result: Any, context: QueryContext) -> ValidationResult:
        """验证实体查询结果"""
        issues = []
        suggestions = []
        
        entity_features = self._extract_entity_features(result)
        query_entities = self._extract_query_entities(context.original_query)
        
        # 实体匹配度验证
        match_score = self._calculate_entity_match_score(entity_features, query_entities)
        
        # 实体完整性验证  
        completeness_score = self._validate_entity_completeness(entity_features)
        
        # 综合计算置信度
        confidence = (match_score * 0.7 + completeness_score * 0.3)
        
        # 调试输出（可选）
        # print(f"  -> 🔍 实体验证详情: 匹配度={match_score:.3f}, 完整性={completeness_score:.3f}, 综合置信度={confidence:.3f}")
        
        threshold = self.config.get('confidence_threshold', 0.6)
        if confidence < threshold:
            issues.append("实体匹配度不足")
            suggestions.append("建议使用更精确的实体名称查询")
        
        return ValidationResult(
            is_valid=confidence >= threshold,
            confidence=confidence,
            issues=issues,
            suggestions=suggestions
        )
    
    def _extract_entity_features(self, result: Any) -> Dict[str, Any]:
        """提取实体特征"""
        features = {
            'names': [],
            'codes': [],
            'identifiers': []
        }
        
        text_fields = self._extract_text_fields(result)
        
        # 提取名称类字段
        name_keywords = ['name', 'title', '名称', '站名']
        for field_name, text_value in text_fields.items():
            field_lower = field_name.lower()
            if any(keyword in field_lower for keyword in name_keywords):
                features['names'].append(text_value)
        
        # 提取编码类字段
        code_keywords = ['code', 'id', 'identifier', '编码', '代码']
        for field_name, text_value in text_fields.items():
            field_lower = field_name.lower()
            if any(keyword in field_lower for keyword in code_keywords):
                features['codes'].append(text_value)
        
        return features
    
    def _extract_query_entities(self, query: str) -> List[str]:
        """从查询中提取实体"""
        # 简单的实体提取策略
        entities = []
        
        # 提取中文实体（2-10个汉字的词组）
        chinese_entities = re.findall(r'[一-龥]{2,10}', query)
        entities.extend(chinese_entities)
        
        # 提取英文实体（首字母大写的词）
        english_entities = re.findall(r'[A-Z][a-z]+', query)
        entities.extend(english_entities)
        
        return entities
    
    def _calculate_entity_match_score(self, entity_features: Dict, query_entities: List[str]) -> float:
        """计算实体匹配分数"""
        if not query_entities:
            return 0.7  # 无查询实体时返回中性分数
        
        result_entities = entity_features.get('names', [])
        if not result_entities:
            return 0.3  # 无结果实体时返回低分
        
        total_matches = 0
        for query_entity in query_entities:
            best_match = 0
            for result_entity in result_entities:
                # 精确匹配
                if query_entity == result_entity:
                    best_match = 1.0
                    break
                # 包含匹配
                elif query_entity in result_entity or result_entity in query_entity:
                    best_match = max(best_match, 0.7)
                # 部分匹配
                else:
                    similarity = len(set(query_entity) & set(result_entity)) / len(set(query_entity) | set(result_entity))
                    best_match = max(best_match, similarity * 0.5)
            
            total_matches += best_match
        
        return total_matches / len(query_entities)
    
    def _validate_entity_completeness(self, entity_features: Dict) -> float:
        """验证实体完整性"""
        score = 0
        
        # 检查是否有名称
        if entity_features.get('names'):
            score += 0.5
        
        # 检查是否有标识符
        if entity_features.get('codes') or entity_features.get('identifiers'):
            score += 0.3
        
        # 检查名称质量
        names = entity_features.get('names', [])
        if names:
            avg_name_length = sum(len(name) for name in names) / len(names)
            if avg_name_length >= 3:  # 名称长度合理
                score += 0.2
        
        return min(score, 1.0)

class UniversalResultSelector:
    """通用结果选择器 - 适配任何返回多结果的工具"""
    
    def __init__(self, config: Dict[str, Any]):
        self.config = config
        self.selection_weights = config.get('selection_weights', {
            'exact_match': 0.3,
            'semantic_similarity': 0.25,
            'context_consistency': 0.2,
            'completeness': 0.15,
            'confidence': 0.1
        })
        self.confidence_threshold = config.get('confidence_threshold', 0.7)
        self.ambiguity_threshold = config.get('ambiguity_threshold', 0.15)
    
    async def select_best_result(self, results: List[Any], context: QueryContext) -> Tuple[Any, str]:
        """选择最佳结果"""
        if not results:
            return None, "没有可用结果"
        
        if len(results) == 1:
            return results[0], "仅有一个结果"
        
        # 计算每个结果的综合分数
        scored_results = []
        for result in results:
            score = await self._calculate_comprehensive_score(result, context)
            scored_results.append((result, score))
        
        # 按分数排序
        scored_results.sort(key=lambda x: x[1], reverse=True)
        
        best_result, best_score = scored_results[0]
        
        # 置信度检查
        if best_score < self.confidence_threshold:
            return await self._handle_low_confidence_scenario(scored_results, context)
        
        # 模糊性检查
        if len(scored_results) > 1:
            second_best_score = scored_results[1][1]
            if best_score - second_best_score < self.ambiguity_threshold:
                return await self._handle_ambiguous_results(scored_results, context)
        
        return best_result, f"最高分数: {best_score:.3f}"
    
    async def _calculate_comprehensive_score(self, result: Any, context: QueryContext) -> float:
        """计算综合分数"""
        scores = {}
        
        # 精确匹配分数
        scores['exact_match'] = self._calculate_exact_match_score(result, context)
        
        # 语义相似度分数
        scores['semantic_similarity'] = self._calculate_semantic_similarity_score(result, context)
        
        # 上下文一致性分数
        scores['context_consistency'] = self._calculate_context_consistency_score(result, context)
        
        # 完整性分数
        scores['completeness'] = self._calculate_completeness_score(result)
        
        # 置信度分数
        scores['confidence'] = self._extract_confidence_score(result)
        
        # 加权计算最终分数
        final_score = sum(scores[key] * self.selection_weights.get(key, 0) for key in scores)
        
        return final_score
    
    def _calculate_exact_match_score(self, result: Any, context: QueryContext) -> float:
        """计算精确匹配分数"""
        query_terms = self._extract_query_terms(context.original_query)
        result_terms = self._extract_result_terms(result)
        
        if not query_terms or not result_terms:
            return 0.5
        
        matches = sum(1 for term in query_terms if any(term in result_term for result_term in result_terms))
        return matches / len(query_terms)
    
    def _calculate_semantic_similarity_score(self, result: Any, context: QueryContext) -> float:
        """计算语义相似度分数（简化版）"""
        query_text = context.original_query.lower()
        result_text = str(result).lower()
        
        # 简单的字符级相似度
        common_chars = set(query_text) & set(result_text)
        total_chars = set(query_text) | set(result_text)
        
        return len(common_chars) / len(total_chars) if total_chars else 0
    
    def _calculate_context_consistency_score(self, result: Any, context: QueryContext) -> float:
        """计算上下文一致性分数"""
        # 与之前结果的一致性检查
        if not context.previous_results:
            return 0.7  # 无历史结果时返回中性分数
        
        consistency_scores = []
        for prev_result in context.previous_results[-3:]:  # 只检查最近3个结果
            similarity = self._calculate_result_similarity(result, prev_result)
            consistency_scores.append(similarity)
        
        return sum(consistency_scores) / len(consistency_scores) if consistency_scores else 0.7
    
    def _calculate_completeness_score(self, result: Any) -> float:
        """计算完整性分数"""
        if isinstance(result, dict):
            # 检查关键字段的存在性
            important_fields = ['name', 'title', 'address', 'location', 'id', 'code']
            present_fields = sum(1 for field in important_fields if any(field in str(key).lower() for key in result.keys()))
            return min(present_fields / 3, 1.0)  # 至少3个重要字段得满分
        elif isinstance(result, str):
            return min(len(result) / 50, 1.0)  # 字符串长度合理性
        else:
            return 0.5
    
    def _extract_confidence_score(self, result: Any) -> float:
        """提取置信度分数"""
        if isinstance(result, dict):
            # 查找置信度相关字段
            confidence_fields = ['confidence', 'score', 'probability', 'certainty']
            for field in confidence_fields:
                for key, value in result.items():
                    if field in str(key).lower() and isinstance(value, (int, float)):
                        return min(value, 1.0)
        
        return 0.5  # 默认置信度
    
    def _extract_query_terms(self, query: str) -> List[str]:
        """从查询中提取关键词"""
        # 去除停用词和标点
        import string
        stop_words = {'的', '了', '在', '是', '和', '与', '或', '但', '然而', '因为', '所以'}
        
        terms = re.findall(r'[a-zA-Z\u4e00-\u9fff]+', query)
        terms = [term for term in terms if term not in stop_words and len(term) > 1]
        
        return terms
    
    def _extract_result_terms(self, result: Any) -> List[str]:
        """从结果中提取文本词条"""
        result_text = str(result)
        terms = re.findall(r'[a-zA-Z\u4e00-\u9fff]+', result_text)
        return [term for term in terms if len(term) > 1]
    
    def _calculate_result_similarity(self, result1: Any, result2: Any) -> float:
        """计算两个结果的相似度"""
        text1 = str(result1).lower()
        text2 = str(result2).lower()
        
        # 简单的文本相似度
        common_chars = set(text1) & set(text2)
        total_chars = set(text1) | set(text2)
        
        return len(common_chars) / len(total_chars) if total_chars else 0
    
    async def _handle_low_confidence_scenario(self, scored_results: List[Tuple[Any, float]], context: QueryContext) -> Tuple[Any, str]:
        """处理低置信度场景"""
        best_result, best_score = scored_results[0]
        
        reason = f"低置信度选择 (分数: {best_score:.3f}，阈值: {self.confidence_threshold})"
        return best_result, reason
    
    async def _handle_ambiguous_results(self, scored_results: List[Tuple[Any, float]], context: QueryContext) -> Tuple[Any, str]:
        """处理模糊结果场景"""
        best_result, best_score = scored_results[0]
        second_result, second_score = scored_results[1]
        
        reason = f"模糊选择 (最高: {best_score:.3f}，次高: {second_score:.3f}，差异: {best_score - second_score:.3f})"
        return best_result, reason

class UniversalValidationEngine:
    """通用验证引擎 - 配置驱动的验证系统"""
    
    def __init__(self, config_path: str = "validation_config.json"):
        self.config = self._load_config(config_path)
        self.strategies = self._initialize_strategies()
        self.result_selector = UniversalResultSelector(self.config.get('validation_strategies', {}).get('default', {}))
    
    def _load_config(self, config_path: str) -> Dict[str, Any]:
        """加载配置文件"""
        try:
            full_path = Path(__file__).parent.parent / config_path
            with open(full_path, 'r', encoding='utf-8') as f:
                return json.load(f)
        except Exception as e:
            print(f"⚠️ 加载验证配置失败: {e}，使用默认配置")
            return self._get_default_config()
    
    def _get_default_config(self) -> Dict[str, Any]:
        """获取默认配置"""
        return {
            "validation_strategies": {
                "default": {
                    "strategies": ["basic"],
                    "confidence_threshold": 0.5
                }
            },
            "result_selection": {
                "enable_smart_selection": True
            }
        }
    
    def _initialize_strategies(self) -> Dict[str, BaseValidationStrategy]:
        """初始化验证策略"""
        strategies = {}
        
        # 注册内置策略
        strategies['geographic'] = GeographicValidationStrategy(self.config.get('validation_strategies', {}).get('geographic_tools', {}))
        strategies['entity'] = EntityValidationStrategy(self.config.get('validation_strategies', {}).get('railway_tools', {}))
        
        return strategies
    
    def get_tool_config(self, tool_name: str) -> Dict[str, Any]:
        """根据工具名获取配置"""
        tool_configs = self.config.get('validation_strategies', {})
        
        # 匹配工具模式
        for config_name, config_data in tool_configs.items():
            tool_patterns = config_data.get('tool_patterns', [])
            for pattern in tool_patterns:
                # 处理通配符模式匹配
                if '*' in pattern:
                    pattern_prefix = pattern.split('*')[0]
                    if tool_name.startswith(pattern_prefix):
                        return config_data
                elif pattern == tool_name:
                    return config_data
        # 返回默认配置
        return tool_configs.get('default', {})
    
    async def validate_and_select(self, tool_name: str, results: List[Any], context: QueryContext) -> Tuple[Any, ValidationResult]:
        """验证并选择最佳结果"""
        if not results:
            return None, ValidationResult(
                is_valid=False,
                confidence=0,
                issues=["没有可用结果"],
                suggestions=["请检查查询参数并重试"]
            )
        
        tool_config = self.get_tool_config(tool_name)
        
        # 如果只有一个结果，直接验证
        if len(results) == 1:
            validation_result = await self._validate_single_result(results[0], context, tool_config)
            return results[0], validation_result
        
        # 多结果情况：先选择，再验证
        if self.config.get('result_selection', {}).get('enable_smart_selection', True):
            selector_config = {**tool_config, **self.config.get('result_selection', {})}
            selector = UniversalResultSelector(selector_config)
            selected_result, selection_reason = await selector.select_best_result(results, context)
            
            if selected_result is not None:
                validation_result = await self._validate_single_result(selected_result, context, tool_config)
                validation_result.selection_reason = selection_reason
                validation_result.selected_result = selected_result
                
                return selected_result, validation_result
        
        # 备用方案：选择第一个结果
        validation_result = await self._validate_single_result(results[0], context, tool_config)
        validation_result.selection_reason = "默认选择第一个结果"
        validation_result.selected_result = results[0]
        
        return results[0], validation_result
    
    async def _validate_single_result(self, result: Any, context: QueryContext, tool_config: Dict[str, Any]) -> ValidationResult:
        """验证单个结果"""
        strategy_names = tool_config.get('strategies', ['basic'])
        validation_results = []
        
        for strategy_name in strategy_names:
            if strategy_name in self.strategies:
                strategy = self.strategies[strategy_name]
                try:
                    validation = await strategy.validate_result(result, context)
                    validation_results.append(validation)
                except Exception as e:
                    print(f"⚠️ 验证策略 {strategy_name} 执行失败: {e}")
        
        # 合并验证结果
        if not validation_results:
            return ValidationResult(
                is_valid=True,
                confidence=0.5,
                issues=[],
                suggestions=[]
            )
        
        # 计算综合验证结果
        avg_confidence = sum(vr.confidence for vr in validation_results) / len(validation_results)
        all_issues = []
        all_suggestions = []
        
        for vr in validation_results:
            all_issues.extend(vr.issues)
            all_suggestions.extend(vr.suggestions)
        
        # 去重
        all_issues = list(set(all_issues))
        all_suggestions = list(set(all_suggestions))
        
        is_valid = avg_confidence >= tool_config.get('confidence_threshold', 0.5)
        
        return ValidationResult(
            is_valid=is_valid,
            confidence=avg_confidence,
            issues=all_issues,
            suggestions=all_suggestions
        )