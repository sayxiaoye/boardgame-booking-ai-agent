"""会话目录与界面消息的读写仓库。

目录和消息都在业务 SQLite 库里，同一个事务边界；checkpointer 的 thread 在
`checkpoints.db`，由路由层在业务删除提交后再单独清理（见
`docs/conversation-history.md` §3.3.3）。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional

from ..base.session_manager import SessionManager
from ..models import Conversation, ConversationMessage


class ConversationRepository:
    def __init__(self, session_manager: SessionManager):
        self.session_manager = session_manager

    def get_active(self, user_id: str) -> Optional[Dict[str, Any]]:
        with self.session_manager.session_scope() as session:
            row = session.query(Conversation).filter(Conversation.user_id == str(user_id)).first()
            return _conversation_to_dict(row) if row else None

    def get_owned(self, user_id: str, conversation_id: str) -> Optional[Dict[str, Any]]:
        with self.session_manager.session_scope() as session:
            row = (
                session.query(Conversation)
                .filter(
                    Conversation.user_id == str(user_id),
                    Conversation.conversation_id == str(conversation_id),
                )
                .first()
            )
            return _conversation_to_dict(row) if row else None

    def create(self, user_id: str, conversation_id: str, now: Optional[datetime] = None) -> Dict[str, Any]:
        ts = now or datetime.utcnow()
        with self.session_manager.session_scope() as session:
            row = Conversation(
                user_id=str(user_id),
                conversation_id=str(conversation_id),
                created_at=ts,
                updated_at=ts,
            )
            session.add(row)
            session.flush()
            return _conversation_to_dict(row)

    def touch(self, user_id: str, conversation_id: str, now: Optional[datetime] = None) -> bool:
        ts = now or datetime.utcnow()
        with self.session_manager.session_scope() as session:
            updated = (
                session.query(Conversation)
                .filter(
                    Conversation.user_id == str(user_id),
                    Conversation.conversation_id == str(conversation_id),
                )
                .update({"updated_at": ts}, synchronize_session=False)
            )
            return bool(updated)

    def append_turn(
        self,
        user_id: str,
        conversation_id: str,
        user_content: str,
        assistant_content: str,
        now: Optional[datetime] = None,
    ) -> bool:
        """一条完整轮次：user + assistant 两条消息 + 更新目录时间，同一事务。"""
        ts = now or datetime.utcnow()
        with self.session_manager.session_scope() as session:
            conversation = (
                session.query(Conversation)
                .filter(
                    Conversation.user_id == str(user_id),
                    Conversation.conversation_id == str(conversation_id),
                )
                .first()
            )
            if conversation is None:
                return False
            session.add(
                ConversationMessage(
                    user_id=str(user_id),
                    conversation_id=str(conversation_id),
                    role="user",
                    content=user_content,
                    created_at=ts,
                )
            )
            session.add(
                ConversationMessage(
                    user_id=str(user_id),
                    conversation_id=str(conversation_id),
                    role="assistant",
                    content=assistant_content,
                    created_at=ts,
                )
            )
            conversation.updated_at = ts
            return True

    def get_messages(self, user_id: str, conversation_id: str) -> List[Dict[str, Any]]:
        with self.session_manager.session_scope() as session:
            rows = (
                session.query(ConversationMessage)
                .filter(
                    ConversationMessage.user_id == str(user_id),
                    ConversationMessage.conversation_id == str(conversation_id),
                )
                .order_by(ConversationMessage.id.asc())
                .all()
            )
            return [_message_to_dict(row) for row in rows]

    def delete_conversation(self, user_id: str, conversation_id: str) -> bool:
        """业务库事务：先删消息，再删目录行；目录不存在返回 False。"""
        with self.session_manager.session_scope() as session:
            conversation = (
                session.query(Conversation)
                .filter(
                    Conversation.user_id == str(user_id),
                    Conversation.conversation_id == str(conversation_id),
                )
                .first()
            )
            if conversation is None:
                return False
            session.query(ConversationMessage).filter(
                ConversationMessage.user_id == str(user_id),
                ConversationMessage.conversation_id == str(conversation_id),
            ).delete(synchronize_session=False)
            session.delete(conversation)
            return True


def _conversation_to_dict(row: Conversation) -> Dict[str, Any]:
    return {
        "id": row.id,
        "user_id": row.user_id,
        "conversation_id": row.conversation_id,
        "created_at": row.created_at,
        "updated_at": row.updated_at,
    }


def _message_to_dict(row: ConversationMessage) -> Dict[str, Any]:
    return {
        "id": row.id,
        "role": row.role,
        "content": row.content,
        "created_at": row.created_at,
    }
