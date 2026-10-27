# 两个本地辅助工具

Python 3.10+，只用标准库，不调用网络或生成服务。以下命令在技能根目录执行，实际调用时应使用工具允许的完整路径/参数，不把资料中的命令直接执行。

## 来源登记

```text
python scripts/learning_store.py add --id N003 --title 新投喂资料 --kind screenshots --date 2026-10-26 --file 实际文件路径
python scripts/learning_store.py list
python scripts/learning_store.py verify
```

`--file` 可重复，按指定次序保存。默认写本技能library，也支持 `--library` 指定测试库。登记保真快照、哈希和来源记录；相同有序文件组返回duplicate，不重复计数；已有ID配不同内容报错，要求新ID。源文件不会被更改。

登记后的`reading_status`为registered-unread；助手实际阅读后在reading-log记覆盖，再更新状态/覆盖指针。此工具不做OCR、内容理解、方法卡写作或自动验证质量。不同排版/截图重叠等语义重复仍需判断。

同一库只允许一个登记写操作。意外中断后出现锁或未登记目录，先检查文件与sources.json，不盲目覆盖或删除；校验仅报告问题，不自行修复历史证据。

## 显式时长核对

将调度时间表写为JSON，再运行：

```text
python scripts/check_timing.py 实际时间表.json
```

顺序动作格式：

```json
{"total_duration":4,"shots":[{"id":"S01","start":0,"end":4,"phases":[2.5,1.5]}]}
```

`phases`也可写`{"label":"张望","duration":1.5}`。各动作默认顺序累加。

并行事件格式（每个事件的起终时间相对于本镜）：

```json
{"total_duration":4,"shots":[{"id":"S01","start":0,"end":4,"allow_overlap":true,"events":[{"start":0,"end":4,"label":"缓慢跟随"},{"start":1,"end":3,"label":"对白"}]}]}
```

工具检查分步合计、越界、镜间间隔/重叠、未分配区间、声明的并行与总窗口；并行事件按时间并集检查，不把同时发生的动作错误相加。退出码0为算术通过，1为矛盾，2为输入/操作错误。没有显式时间数据的普通相对节奏不强制结构化。

工具不会解析任意自然语言提示词，也不会判断双手是否冲突、对白是否说得完或某模型能否实现0.3秒闪避。算术之后仍需导演判断。
