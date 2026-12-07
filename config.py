"""项目级常量。

集中放置跨模块共享的版本号，避免 database <-> experiment 的循环导入。
"""

# 实验版本（V0.5 预实验版）。记录到参与者数据中，便于后续区分不同批次。
EXPERIMENT_VERSION = "0.5"
