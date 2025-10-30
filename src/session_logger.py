"""
会话日志管理器
负责记录和管理 API 会话的日志信息
"""

import json
import os
from datetime import datetime
from typing import Dict, Any, Optional
from pathlib import Path


class SessionLogger:
    """会话日志管理器"""
    
    def __init__(self, logs_dir: str = "logs"):
        """
        初始化会话日志管理器
        
        Args:
            logs_dir: 日志文件存储目录
        """
        self.logs_dir = Path(logs_dir)
        self.sessions_dir = self.logs_dir / "sessions"
        
        # 确保目录存在
        self.sessions_dir.mkdir(parents=True, exist_ok=True)
    
    def _get_session_log_path(self, session_id: str) -> Path:
        """获取会话日志文件路径"""
        return self.sessions_dir / f"session_{session_id}.json"
    
    def _get_session_logs_index_path(self) -> Path:
        """获取会话日志索引文件路径"""
        return self.logs_dir / "session_logs_index.json"
    
    def log_session_created(self, session_id: str, request_data: Optional[Dict[str, Any]] = None):
        """
        记录会话创建日志
        
        Args:
            session_id: 会话ID
            request_data: 请求数据
        """
        log_entry = {
            "timestamp": datetime.now().isoformat(),
            "event": "session_created",
            "session_id": session_id,
            "request_data": request_data or {}
        }
        
        self._write_log_entry(session_id, log_entry)
        self._update_session_index(session_id, "created")
    
    def log_user_input(self, session_id: str, query: str, model: str):
        """
        记录用户输入
        
        Args:
            session_id: 会话ID
            query: 用户查询
            model: 使用的模型
        """
        log_entry = {
            "timestamp": datetime.now().isoformat(),
            "type": "user_input",
            "session_id": session_id,
            "content": query,
            "model": model
        }
        
        self._write_log_entry(session_id, log_entry)
        self._update_session_index(session_id, "user_input")
    
    def log_model_output(self, session_id: str, response: str, model: str, 
                        response_type: str = "stream", 
                        metadata: Optional[Dict[str, Any]] = None):
        """
        记录模型输出
        
        Args:
            session_id: 会话ID
            response: 模型响应内容
            model: 使用的模型
            response_type: 响应类型 (stream/normal)
            metadata: 额外元数据
        """
        log_entry = {
            "timestamp": datetime.now().isoformat(),
            "type": "model_output",
            "session_id": session_id,
            "content": response,
            "model": model,
            "response_type": response_type,
            "metadata": metadata or {}
        }
        
        self._write_log_entry(session_id, log_entry)
        self._update_session_index(session_id, "model_output")
    
    def log_session_chat(self, session_id: str, query: str, model: str, 
                        response_type: str = "stream", 
                        response_data: Optional[Dict[str, Any]] = None):
        """
        记录会话聊天日志（兼容性方法）
        
        Args:
            session_id: 会话ID
            query: 用户查询
            model: 使用的模型
            response_type: 响应类型 (stream/normal)
            response_data: 响应数据
        """
        # 记录用户输入
        self.log_user_input(session_id, query, model)
        
        # 如果有响应数据，记录模型输出
        if response_data and response_data.get('response'):
            self.log_model_output(session_id, response_data['response'], model, response_type)
    
    def log_session_deleted(self, session_id: str, reason: str = "manual"):
        """
        记录会话删除日志
        
        Args:
            session_id: 会话ID
            reason: 删除原因
        """
        log_entry = {
            "timestamp": datetime.now().isoformat(),
            "event": "session_deleted",
            "session_id": session_id,
            "reason": reason
        }
        
        self._write_log_entry(session_id, log_entry)
        self._update_session_index(session_id, "deleted")
    
    def log_session_error(self, session_id: str, error: str, error_type: str = "unknown"):
        """
        记录会话错误日志
        
        Args:
            session_id: 会话ID
            error: 错误信息
            error_type: 错误类型
        """
        log_entry = {
            "timestamp": datetime.now().isoformat(),
            "event": "session_error",
            "session_id": session_id,
            "error": error,
            "error_type": error_type
        }
        
        self._write_log_entry(session_id, log_entry)
        self._update_session_index(session_id, "error")
    
    def _write_log_entry(self, session_id: str, log_entry: Dict[str, Any]):
        """写入日志条目到会话日志文件"""
        log_path = self._get_session_log_path(session_id)
        
        # 读取现有日志
        if log_path.exists():
            try:
                with open(log_path, 'r', encoding='utf-8') as f:
                    logs = json.load(f)
            except (json.JSONDecodeError, FileNotFoundError):
                logs = []
        else:
            logs = []
        
        # 添加新日志条目
        logs.append(log_entry)
        
        # 写入文件
        with open(log_path, 'w', encoding='utf-8') as f:
            json.dump(logs, f, ensure_ascii=False, indent=2)
    
    def _update_session_index(self, session_id: str, event: str):
        """更新会话日志索引"""
        index_path = self._get_session_logs_index_path()
        
        # 读取现有索引
        if index_path.exists():
            try:
                with open(index_path, 'r', encoding='utf-8') as f:
                    index = json.load(f)
            except (json.JSONDecodeError, FileNotFoundError):
                index = {}
        else:
            index = {}
        
        # 更新索引
        if session_id not in index:
            index[session_id] = {
                "created_at": datetime.now().isoformat(),
                "last_activity": datetime.now().isoformat(),
                "events": []
            }
        
        index[session_id]["last_activity"] = datetime.now().isoformat()
        index[session_id]["events"].append({
            "event": event,
            "timestamp": datetime.now().isoformat()
        })
        
        # 写入索引文件
        with open(index_path, 'w', encoding='utf-8') as f:
            json.dump(index, f, ensure_ascii=False, indent=2)
    
    def get_session_logs(self, session_id: str) -> list:
        """
        获取指定会话的日志
        
        Args:
            session_id: 会话ID
            
        Returns:
            会话日志列表
        """
        log_path = self._get_session_log_path(session_id)
        
        if not log_path.exists():
            return []
        
        try:
            with open(log_path, 'r', encoding='utf-8') as f:
                return json.load(f)
        except (json.JSONDecodeError, FileNotFoundError):
            return []
    
    def get_session_index(self) -> Dict[str, Any]:
        """
        获取会话日志索引
        
        Returns:
            会话索引字典
        """
        index_path = self._get_session_logs_index_path()
        
        if not index_path.exists():
            return {}
        
        try:
            with open(index_path, 'r', encoding='utf-8') as f:
                return json.load(f)
        except (json.JSONDecodeError, FileNotFoundError):
            return {}
    
    def cleanup_old_logs(self, days: int = 30):
        """
        清理旧日志文件
        
        Args:
            days: 保留天数
        """
        from datetime import timedelta
        
        cutoff_date = datetime.now() - timedelta(days=days)
        
        # 清理会话日志文件
        for log_file in self.sessions_dir.glob("session_*.json"):
            try:
                file_time = datetime.fromtimestamp(log_file.stat().st_mtime)
                if file_time < cutoff_date:
                    log_file.unlink()
                    print(f"已删除旧日志文件: {log_file}")
            except Exception as e:
                print(f"删除日志文件失败 {log_file}: {e}")
        
        # 更新索引
        self._rebuild_index()
    
    def _rebuild_index(self):
        """重建会话日志索引"""
        index = {}
        
        for log_file in self.sessions_dir.glob("session_*.json"):
            try:
                session_id = log_file.stem.replace("session_", "")
                with open(log_file, 'r', encoding='utf-8') as f:
                    logs = json.load(f)
                
                if logs:
                    index[session_id] = {
                        "created_at": logs[0]["timestamp"],
                        "last_activity": logs[-1]["timestamp"],
                        "events": [log["event"] for log in logs]
                    }
            except Exception as e:
                print(f"重建索引时处理文件失败 {log_file}: {e}")
        
        # 写入新索引
        index_path = self._get_session_logs_index_path()
        with open(index_path, 'w', encoding='utf-8') as f:
            json.dump(index, f, ensure_ascii=False, indent=2)
