"""子图。

两种挂法（按父子状态是否同构选）：

- 挂成主图节点（`commit.py`）：与主图共用 `State` 与 checkpointer，主图里只出现一个节点名；
- 节点内调用的局部图（`consult_reason_act/`）：私有 `State`，靠 runner 在边界转换，不写主图拓扑。
"""
