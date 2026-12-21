"""会话目录与界面消息的服务层。

只做数据访问门面，不做 HTTP 校验、不碰 checkpointer 删除线程。
`create_or_get_active` 是唯一创建入口；流式路径只用 `touch` / `append_turn`，
未知 id 不会在这里被隐式创建。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional
from uuid import uuid4

from sqlalchemy.exc import IntegrityError

from boardgame_booking.config.paths import DEFAULT_DSN
from boardgame_booking.db.db_router import shared_router


class ConversationService:
    def __init__(self, db_path: str = DEFAULT_DSN, router=None):
        self.db_router = router or shared_router(db_path)
        self.conversation_repo = self.db_router.conversations

    def create_or_get_active(self, user_id: str) -> Dict[str, Any]:
        """每用户唯一活跃会话：已有返回原行，没有才插入新 id。

        两个窗口同时创建时靠 `conversations.user_id` 唯一约束兜底：
        输的那一方捕获 IntegrityError 后重读活跃行，两边拿同一个 id。
        """
        uid = str(user_id)
        existing = self.conversation_repo.get_active(uid)
        if existing is not None:
            return existing
        try:
            return self.conversation_repo.create(uid, uuid4().hex)
        except IntegrityError:
            existing = self.conversation_repo.get_active(uid)
            if existing is not None:
                return existing
            raise

    def get_active(self, user_id: str) -> Optional[Dict[str, Any]]:
        return self.conversation_repo.get_active(str(user_id))

    def get_owned(self, user_id: str, conversation_id: str) -> Optional[Dict[str, Any]]:
        return self.conversation_repo.get_owned(str(user_id), str(conversation_id))

    def touch(self, user_id: str, conversation_id: str) -> bool:
        return self.conversation_repo.touch(str(user_id), str(conversation_id))

    def append_turn(
        self,
        user_id: str,
        conversation_id: str,
        user_content: str,
        assistant_content: str,
    ) -> bool:
        return self.conversation_repo.append_turn(
            str(user_id),
            str(conversation_id),
            user_content,
            assistant_content,
        )

    def latest(self, user_id: str) -> Optional[Dict[str, Any]]:
        active = self.conversation_repo.get_active(str(user_id))
        if active is None:
            return None
        return {
            "conversation_id": active["conversation_id"],
            "messages": self.conversation_repo.get_messages(str(user_id), active["conversation_id"]),
        }

    def messages(self, user_id: str, conversation_id: str) -> Optional[List[Dict[str, Any]]]:
        if self.conversation_repo.get_owned(str(user_id), str(conversation_id)) is None:
            return None
        return self.conversation_repo.get_messages(str(user_id), str(conversation_id))

    def delete_conversation(self, user_id: str, conversation_id: str) -> bool:
        return self.conversation_repo.delete_conversation(str(user_id), str(conversation_id))
