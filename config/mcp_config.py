import os
from dotenv import load_dotenv

load_dotenv()

class MCPConfig:
    # 高德地图MCP配置
    AMAP_API_KEY = os.getenv("AMAP_API_KEY")
    
    # MCP传输方式配置（推荐stdio + npx）
    TRANSPORT_TYPE = "stdio"
    
    # stdio传输配置（使用npx）
    STDIO_COMMAND = "npx"
    STDIO_ARGS = ["-y", "@amap/amap-maps-mcp-server"]
    
    # streamable传输备选配置
    STREAMABLE_COMMAND = "npx"
    STREAMABLE_ARGS = ["-y", "@amap/amap-maps-mcp-server"]
    STREAMABLE_URL = "http://localhost:3000"
