#!/usr/bin/env python3
"""
启动 PathPilot API 服务器
"""

import sys
import os
import uvicorn

# 添加项目路径
sys.path.append(os.path.dirname(os.path.abspath(__file__)))

def main():
    """启动 API 服务器"""
    print("=== PathPilot API 服务器 ===")
    print("正在启动服务器...")
    print()
    print("API 文档地址:")
    print("  - Swagger UI: http://127.0.0.1:8090/docs")
    print("  - ReDoc: http://127.0.0.1:8090/redoc")
    print()
    print("API 端点:")
    print("  - 健康检查: GET /api/v1/health")
    print("  - 模型列表: GET /api/v1/models")
    print("  - 创建会话: POST /api/v1/sessions")
    print("  - 获取会话: GET /api/v1/sessions/{session_id}")
    print("  - 删除会话: DELETE /api/v1/sessions/{session_id}")
    print("  - 聊天: POST /api/v1/sessions/{session_id}/chat")
    print("  - 会话日志: GET /api/v1/sessions/{session_id}/logs")
    print("  - 对话记录: GET /api/v1/sessions/{session_id}/conversation")
    print("  - 日志索引: GET /api/v1/sessions/logs/index")
    print()
    print("兼容性端点:")
    print("  - 模型列表: GET /models")
    print("  - 创建会话: POST /new_session")
    print("  - 会话状态: GET /session_state/{session_id}")
    print("  - 流式聊天: POST /stream/{session_id}")
    print()
    print("按 Ctrl+C 停止服务器")
    print("=" * 50)
    
    try:
        uvicorn.run(
            "src.web_ui:app",
            host="0.0.0.0",
            port=8090,
            reload=False,
            log_level="info"
        )
    except KeyboardInterrupt:
        print("\n服务器已停止")
    except Exception as e:
        print(f"服务器启动失败: {e}")
        sys.exit(1)

if __name__ == "__main__":
    main()


