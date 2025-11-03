# 携程 MCP Header 认证修改总结

## ✅ 已完成的修改

### 1. 修改 `src/multi_mcp_manager.py`

#### 修改点1：配置加载时识别 Header 认证需求
- 对于 `ctrip` 服务器，自动启用 Header 认证
- API Key 不再添加到 URL 参数，而是保存到配置中用于后续 Header 传递

```python
# 检查是否需要Header认证（通过配置中的auth_header字段，或服务器名称判断）
use_header_auth = cfg.get('auth_header', False) or server_name == 'ctrip'

# 如果使用Header认证，不在URL中添加key；否则保持原有逻辑
if api_key and not use_header_auth and "key=" not in url:
    # 原有的URL参数添加逻辑
```

#### 修改点2：连接时使用 Header 传递 API Key
- 从配置中获取 API Key
- 智能处理：如果 API Key 已包含 `Bearer ` 前缀则不重复添加
- 通过 `streamablehttp_client` 的 `headers` 参数传递

```python
api_key = config.get('api_key')
if api_key:
    auth_value = api_key if api_key.startswith('Bearer ') else f'Bearer {api_key}'
    headers = {
        'Authorization': auth_value
    }
    read, write, _ = await exit_stack.enter_async_context(
        streamablehttp_client(config['url'], headers=headers)
    )
```

### 2. 测试结果

#### ✅ Header 认证已正确实现
- API Key 已从环境变量 `CTRIP_MCP_TOKEN` 正确读取
- Header 已正确设置：`Authorization: Bearer <token>`
- 代码逻辑已修改为通过 Header 传递而不是 URL 参数

#### ⚠️ 仍然遇到 502 Bad Gateway 错误
这可能是以下原因之一：

1. **服务器端问题**
   - 上游服务可能确实有问题
   - 网关配置可能有问题

2. **Header 格式问题**（不太可能，因为已经正确设置了）
   - 可能需要其他 Header 字段
   - 可能需要特定的 Content-Type

3. **网络/防火墙问题**
   - 从当前机器可能无法访问 192.168.3.70:10086
   - 防火墙可能阻止连接

## 📋 当前配置状态

### 环境变量
- `CTRIP_MCP_URL`: http://192.168.3.70:10086/mcp （或从环境变量读取）
- `CTRIP_MCP_TOKEN`: Bearer eyJhbGci...（163字符，已包含Bearer前缀）

### 认证方式
- ✅ 使用 HTTP Header 认证
- ✅ Header 名称：`Authorization`
- ✅ Header 值：`Bearer <token>`（已正确处理前缀）

## 🔍 调试建议

1. **测试服务可达性**
   ```bash
   curl -v http://192.168.3.70:10086/mcp -H "Authorization: Bearer <token>"
   ```

2. **检查服务端日志**
   - 查看服务器是否收到请求
   - 查看是否有认证错误
   - 查看是否有其他错误信息

3. **验证 API Key**
   - 确认 API Key 是否有效
   - 确认 API Key 是否需要特定格式

4. **检查服务端配置**
   - 确认服务端是否期望特定的 Header 格式
   - 确认是否需要其他认证字段

## 📝 代码修改清单

- [x] `src/multi_mcp_manager.py` - 添加 Header 认证支持
  - [x] 配置加载时识别 ctrip 使用 Header 认证
  - [x] 连接时通过 headers 参数传递 API Key
  - [x] 智能处理 Bearer 前缀（避免重复）

## 🎯 下一步

一旦连接成功，我们需要：
1. 列出携程 MCP 服务提供的所有工具
2. 分析酒店搜索相关工具
3. 制定参数映射方案
4. 更新配置文件

## 💡 如果连接持续失败

建议：
1. 使用 Postman 或 curl 直接测试服务，验证 API Key 是否正确
2. 检查服务端是否正常运行且可访问
3. 确认网络连接是否正常
4. 如果可能，查看服务端的日志以获取更多错误信息

