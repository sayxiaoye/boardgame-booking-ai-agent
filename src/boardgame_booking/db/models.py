from sqlalchemy import Boolean, Column, Index, Integer, String, DateTime, ForeignKey, Text, JSON
from sqlalchemy.orm import declarative_base, relationship
from datetime import datetime

Base = declarative_base()


class Host(Base):
    __tablename__ = "hosts"
    id = Column(Integer, primary_key=True)
    name = Column(String, unique=True, nullable=False)
    gender = Column(String, nullable=True)
    host_types = Column(JSON, nullable=False)
    specialty = Column(String, nullable=True)
    schedules = relationship("HostSchedule", back_populates="host", cascade="all, delete-orphan")


class HostSchedule(Base):
    __tablename__ = "host_schedules"
    id = Column(Integer, primary_key=True)
    host_id = Column(Integer, ForeignKey("hosts.id"))
    start_time = Column(DateTime, nullable=False)
    end_time = Column(DateTime, nullable=False)
    status = Column(String, nullable=False)  # 'busy' or 'free'
    booking_id = Column(Integer, nullable=True)
    host = relationship("Host", back_populates="schedules")


class Game(Base):
    __tablename__ = "games"
    id = Column(Integer, primary_key=True)
    name = Column(String, unique=True, nullable=False)
    min_players = Column(Integer, nullable=False)
    max_players = Column(Integer, nullable=False)
    duration_min = Column(Integer, nullable=False)
    needs_host = Column(Boolean, nullable=False, default=True)
    allowed_host_types = Column(JSON, nullable=False)


class KnowledgeDocument(Base):
    __tablename__ = "knowledge_documents"
    id = Column(Integer, primary_key=True)
    content = Column(Text, nullable=False)
    category = Column(String, nullable=False)
    keywords = Column(JSON, nullable=True)
    embedding = Column(JSON, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    is_active = Column(Integer, default=1)


class User(Base):
    __tablename__ = "users"
    id = Column(Integer, primary_key=True)
    username = Column(String, unique=True, nullable=False)
    password_hash = Column(String, nullable=False)
    display_name = Column(String, nullable=False)


class UserBehavior(Base):
    __tablename__ = "user_behaviors"
    id = Column(Integer, primary_key=True)
    user_id = Column(String, nullable=False, default="default_user")
    action_type = Column(String, nullable=False)  # 'booking', 'consultation', ...
    action_data = Column(JSON, nullable=True)
    host_id = Column(Integer, ForeignKey("hosts.id"), nullable=True)
    conversation_id = Column(String, nullable=True)  # 这次对话的 id（不是用户键）
    created_at = Column(DateTime, default=datetime.utcnow)
    host = relationship("Host")


class UserPreference(Base):
    __tablename__ = "user_preferences"
    id = Column(Integer, primary_key=True)
    user_id = Column(String, nullable=False, default="default_user")
    preference_type = Column(String, nullable=False)  # 'host', 'host_type', 'game', 'time'
    preference_value = Column(String, nullable=False)
    confidence_score = Column(Integer, default=1)
    last_updated = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class Conversation(Base):
    """每用户唯一的活跃会话目录（与 checkpointer 的执行状态分开）。

    `user_id` 唯一：产品模型强制每用户一条活跃会话；清空时删掉这一行，
    下次创建再生成新的 `conversation_id`。真正的 `pending` / `draft` /
    `booking` 仍在 `checkpoints.db`，这里只记目录和界面消息。
    """

    __tablename__ = "conversations"

    id = Column(Integer, primary_key=True)
    user_id = Column(String, nullable=False, unique=True)
    conversation_id = Column(String, nullable=False, unique=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow)


class ConversationMessage(Base):
    """会话界面上曾显示过的消息（user 原文 / assistant 带标签文本）。"""

    __tablename__ = "conversation_messages"

    id = Column(Integer, primary_key=True)
    user_id = Column(String, nullable=False)
    conversation_id = Column(String, nullable=False)
    role = Column(String, nullable=False)  # user / assistant
    content = Column(Text, nullable=False)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)

    __table_args__ = (
        Index("ix_conversation_messages_lookup", "user_id", "conversation_id", "id"),
    )


class Booking(Base):
    """一次预约的**事实**（`host_schedules` 只是它占用的时间块）。

    为什么单独一张表而不是给 `host_schedules` 加列：
    - 档期行回答"这个主持人的这段时间被占了"，预约行回答"谁、约了什么、现在什么状态"；
    - 自助单不占主持人档期，但同样是一次真实预约 —— 它只能存在于这张表里；
    - 加列要 `ALTER TABLE`（`create_all` 不会做），新建表不用。

    `status`：`booked` / `cancelled`（`completed` 暂不引入，按时间推断）。
    """

    __tablename__ = "bookings"

    id = Column(Integer, primary_key=True)
    user_id = Column(String, nullable=False)          # 谁的单：查询与取消都靠它
    game = Column(String, nullable=False)
    game_id = Column(Integer, nullable=True)
    host_type = Column(String, nullable=True)         # pro_host / staff_guide / self_play / kids_host
    host_id = Column(Integer, nullable=True)          # 实际主持人；自助为 NULL
    host_name = Column(String, nullable=True)         # 落单时的名字快照
    player_count = Column(Integer, nullable=True)
    start_time = Column(DateTime, nullable=False)
    end_time = Column(DateTime, nullable=False)
    duration_minutes = Column(Integer, nullable=True)
    status = Column(String, nullable=False, default="booked")
    schedule_id = Column(Integer, nullable=True)      # 占用的 host_schedules.id；自助为 NULL
    created_at = Column(DateTime, default=datetime.utcnow)
    cancelled_at = Column(DateTime, nullable=True)
    cancel_reason = Column(String, nullable=True)     # user_cancel / store_cancel

    __table_args__ = (
        Index("ix_bookings_user_start", "user_id", "start_time"),
        Index("ix_bookings_status_start", "status", "start_time"),
    )
