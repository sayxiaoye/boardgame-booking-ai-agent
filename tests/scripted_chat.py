"""测试里替掉真实模型，不访问厂商接口。"""

from typing import Dict, List

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from pydantic import ConfigDict, Field


class ScriptedChatModel(BaseChatModel):
    replies: List[str] = Field(default_factory=list)
    script: Dict[str, str] = Field(default_factory=dict)
    seen: List[str] = Field(default_factory=list)

    model_config = ConfigDict(arbitrary_types_allowed=True)

    def _select(self, messages) -> str:
        text = messages[-1].content
        self.seen.append(text)
        if self.replies:
            return self.replies.pop(0)
        for key, value in self.script.items():
            if key != "*" and key in text:
                return value
        return self.script.get("*", "无法解析")

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content=self._select(messages)))])

    async def _agenerate(self, messages, stop=None, run_manager=None, **kwargs):
        return self._generate(messages, stop=stop, run_manager=run_manager, **kwargs)

    @property
    def _llm_type(self) -> str:
        return "scripted"
