"""节点包。

拆分原则不是"一个 if 一个节点"，而是 **按副作用拆**：
  · 纯状态变更（book）               → 一个节点
  · 需要读库（commit_lookup / consult）→ 各自一个节点
  · 需要写库（commit_write）          → 独立一个节点
  · 需要追问（commit_ask / ask_unclear）→ 各自一个节点

这样每个节点要么纯，要么只有一种副作用，测试和观测都容易下手。
"""

from boardgame_booking.graph.nodes.entry import make_entry_nodes
from boardgame_booking.graph.nodes.classify import make_classify_nodes
from boardgame_booking.graph.nodes.booking import make_booking_nodes
from boardgame_booking.graph.nodes.consult import make_consult_nodes
from boardgame_booking.graph.nodes.commit import make_commit_nodes
from boardgame_booking.graph.nodes.finish import make_finish_nodes
from boardgame_booking.graph.nodes.guard import make_guard_nodes
from boardgame_booking.graph.nodes.weather import make_weather_nodes


def make_all_nodes(deps):
    nodes = {}
    for factory in (
        make_entry_nodes,
        make_guard_nodes,
        make_classify_nodes,
        make_booking_nodes,
        make_consult_nodes,
        make_commit_nodes,
        make_weather_nodes,
        make_finish_nodes,
    ):
        nodes.update(factory(deps))
    return nodes


__all__ = ["make_all_nodes"]
