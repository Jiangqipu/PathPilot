#!/usr/bin/env python3
import sys
import os
sys.path.append(os.path.dirname(os.path.abspath(__file__)))

try:
    print("=== 调试LLM模型初始化 ===")
    
    # 测试配置加载
    print("1. 测试配置加载...")
    from config.llm_config import LLMConfig
    print(f"   OPENAI_API_KEY: {'✅' if LLMConfig.OPENAI_API_KEY else '❌'}")
    print(f"   DEEPSEEK_API_KEY: {'✅' if LLMConfig.DEEPSEEK_API_KEY else '❌'}")
    print(f"   DASHSCOPE_API_KEY: {'✅' if LLMConfig.DASHSCOPE_API_KEY else '❌'}")
    
    # 测试LLM管理器初始化
    print("\n2. 测试LLM管理器初始化...")
    from src.unified_llm_manager import UnifiedLLMManager
    llm_manager = UnifiedLLMManager()
    
    print(f"   可用模型数量: {len(llm_manager.available_models)}")
    for i, model in enumerate(llm_manager.available_models, 1):
        print(f"   {i}. {model.display_name} ({model.name})")
    
    # 测试模型选择
    print("\n3. 测试模型选择...")
    if llm_manager.available_models:
        # 自动选择第一个模型
        first_model = llm_manager.available_models[0]
        llm_manager.current_model = first_model
        print(f"   自动选择: {first_model.display_name}")
        print("✅ LLM管理器测试通过")
    else:
        print("❌ 没有可用的LLM模型")
    
except Exception as e:
    print(f"❌ 错误: {e}")
    import traceback
    traceback.print_exc()